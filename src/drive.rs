//! Private OAuth-backed Drive streaming. Tokens and remote IDs never reach browsers.
use axum::{body::Body,http::{header,StatusCode},response::Response};
use serde::{Deserialize,Serialize};
use serde_json::Value;
use std::{collections::BTreeMap,sync::LazyLock,time::Duration};
use tokio::{fs,sync::Mutex,time};
type Problem=(StatusCode,&'static str);
fn unavailable()->Problem{(StatusCode::BAD_GATEWAY,"Google Drive tạm thời chưa trả được video. Hệ thống sẽ thử kết nối lại.")}
#[derive(Clone,Default,Serialize,Deserialize)]
#[serde(default)]
pub(crate) struct Object {pub id:String,pub size:u64,pub md5:String}
impl Object {pub fn valid(&self)->bool{self.size>0&&!self.id.is_empty()&&self.id.len()<=256&&self.id.bytes().all(|b|b.is_ascii_alphanumeric()||b==b'_'||b==b'-')}}
struct Auth {client:String,secret:String,refresh:String,access:String,expires:i64}
fn parse_auth(raw:&str)->Result<Auth,Problem>{
 let mut section=false;let mut values=BTreeMap::new();
 for line in raw.lines().map(str::trim){
  if line.starts_with('['){section=line=="[drive]";continue;}
  if section{if let Some((key,value))=line.split_once('='){values.insert(key.trim(),value.trim());}}
 }
 let token:Value=serde_json::from_str(values.get("token").copied().unwrap_or("{}")).map_err(|_|unavailable())?;
 let client=values.get("client_id").copied().unwrap_or("").to_owned();
 let secret=values.get("client_secret").copied().unwrap_or("").to_owned();
 let refresh=token["refresh_token"].as_str().unwrap_or("").to_owned();
 if !client.ends_with(".apps.googleusercontent.com")||secret.is_empty()||refresh.is_empty(){return Err((StatusCode::CONFLICT,"Kết nối Google Drive bằng OAuth riêng trước khi xem lại."));}
 Ok(Auth{client,secret,refresh,access:token["access_token"].as_str().unwrap_or("").to_owned(),expires:token["expiry"].as_str().and_then(|v|chrono::DateTime::parse_from_rfc3339(v).ok()).map_or(0,|v|v.timestamp())})
}
#[derive(Default)]struct Token {identity:String,value:String,expires:i64}
static TOKEN:LazyLock<Mutex<Token>>=LazyLock::new(Default::default);
static CLIENT:LazyLock<reqwest::Client>=LazyLock::new(||reqwest::Client::builder().connect_timeout(Duration::from_secs(10)).read_timeout(Duration::from_secs(30)).timeout(Duration::from_secs(300)).build().expect("Drive HTTP client"));
async fn access_token(rejected:Option<&str>)->Result<String,Problem>{
 let auth=parse_auth(&fs::read_to_string("/app-data/drive.conf").await.map_err(|_|unavailable())?)?;
 let identity=format!("{}\0{}",auth.client,auth.refresh);let now=chrono::Utc::now().timestamp();let mut cache=TOKEN.lock().await;
 if cache.identity==identity&&cache.expires>now+60&&!cache.value.is_empty()&&rejected!=Some(cache.value.as_str()){return Ok(cache.value.clone());}
 if auth.expires>now+60&&!auth.access.is_empty()&&rejected!=Some(auth.access.as_str()){
  *cache=Token{identity,value:auth.access,expires:auth.expires};return Ok(cache.value.clone());
 }
 let response=CLIENT.post("https://oauth2.googleapis.com/token").form(&[("client_id",auth.client.as_str()),("client_secret",auth.secret.as_str()),("refresh_token",auth.refresh.as_str()),("grant_type","refresh_token")]).timeout(Duration::from_secs(15)).send().await.map_err(|_|unavailable())?;
 if !response.status().is_success(){return Err((StatusCode::BAD_GATEWAY,"Quyền Google Drive đã hết hiệu lực. Kết nối lại OAuth riêng trong quản trị."));}
 let data:Value=response.json().await.map_err(|_|unavailable())?;let value=data["access_token"].as_str().filter(|v|!v.is_empty()).ok_or_else(unavailable)?.to_owned();
 *cache=Token{identity,value,expires:now+data["expires_in"].as_i64().unwrap_or(3600).clamp(60,86400)};Ok(cache.value.clone())
}
fn valid_range(response:&reqwest::Response,start:u64,end:u64,size:u64)->bool{
 let length=end-start+1;
 if response.content_length()!=Some(length){return false;}
 if response.status()==StatusCode::OK{return start==0&&length==size;}
 response.status()==StatusCode::PARTIAL_CONTENT&&response.headers().get(header::CONTENT_RANGE).and_then(|v|v.to_str().ok()).is_some_and(|v|v==format!("bytes {start}-{end}/{size}"))
}
async fn open(object:&Object,start:u64,end:u64,token:&mut String)->Result<reqwest::Response,Problem>{
 for attempt in 0..3{
  let result=time::timeout(Duration::from_secs(12),CLIENT.get(format!("https://www.googleapis.com/drive/v3/files/{}",object.id)).query(&[("alt","media")]).bearer_auth(token.as_str()).header(header::ACCEPT_ENCODING,"identity").header(header::RANGE,format!("bytes={start}-{end}")).send()).await;
  if let Ok(Ok(response))=result{
   if valid_range(&response,start,end,object.size){return Ok(response);}
   if response.status()==StatusCode::UNAUTHORIZED&&attempt<2{*token=access_token(Some(token.as_str())).await?;continue;}
   if !matches!(response.status().as_u16(),403|408|429|500|502|503|504){return Err(unavailable());}
  }
  if attempt<2{time::sleep(Duration::from_millis(300*(attempt+1))).await;}
 }
 Err(unavailable())
}
pub(crate) async fn media(object:Object,start:u64,end:u64,partial:bool,permit:tokio::sync::OwnedSemaphorePermit)->Result<Response,Problem>{
 if !object.valid()||start>end||end>=object.size{return Err(unavailable());}
 let mut token=access_token(None).await?;let mut response=open(&object,start,end,&mut token).await?;
 // Do not acknowledge success until Google sends real video bytes.
 let first=response.chunk().await.map_err(|_|unavailable())?.filter(|v|!v.is_empty()&&v.len() as u64<=end-start+1).ok_or_else(unavailable)?;
 let size=object.size;
 let stream=futures_util::stream::try_unfold((Some(response),object,token,start,end,Some(first),0u8,permit),|(response,object,mut token,offset,end,first,mut retries,permit)|async move{
  if let Some(bytes)=first{let next=offset+bytes.len() as u64;return Ok::<_,std::io::Error>(Some((bytes,(response,object,token,next,end,None,retries,permit))));}
  if offset>end{return Ok(None);}
  let mut response=response;
  loop{
   if response.is_none(){response=Some(open(&object,offset,end,&mut token).await.map_err(|_|std::io::Error::other("Drive reconnect failed"))?);}
   match response.as_mut().unwrap().chunk().await{
    Ok(Some(bytes)) if !bytes.is_empty()&&bytes.len() as u64<=end-offset+1=>{let next=offset+bytes.len() as u64;return Ok(Some((bytes,(response,object,token,next,end,None,retries,permit))));},
    _ if retries<2=>{retries+=1;response=None;time::sleep(Duration::from_millis(300)).await;},
    _=>return Err(std::io::Error::new(std::io::ErrorKind::UnexpectedEof,"Drive stream interrupted"))
   }
  }
 });
 let mut response=crate::cloud::media_response(Body::from_stream(stream),start,end,size,partial)?;
 response.headers_mut().insert("X-CameraHome-Playback",header::HeaderValue::from_static("drive-direct"));Ok(response)
}
#[cfg(test)]mod tests{
 use super::*;
 #[test]fn oauth_requires_own_client_and_reads_only_drive_section(){
  assert!(parse_auth("[drive]\ntoken = {}").is_err());
  let auth=parse_auth("[other]\nclient_id = wrong\n[drive]\nclient_id=test.apps.googleusercontent.com\nclient_secret=own\ntoken={\"refresh_token\":\"refresh\",\"access_token\":\"access\",\"expiry\":\"2026-11-29T00:00:00Z\"}").unwrap();
  assert_eq!(auth.client,"test.apps.googleusercontent.com");assert_eq!(auth.access,"access");assert!(auth.expires>0);
 }
 #[test]fn file_identity_cannot_inject_a_path_or_query(){for id in ["../other","id?alt=media","a/b","", "x\r\nheader"]{assert!(!Object{id:id.into(),size:10,..Default::default()}.valid());}assert!(Object{id:"A_z-09".into(),size:10,..Default::default()}.valid());}
 #[tokio::test]async fn range_rejects_an_ignored_seek_or_a_truncated_response(){
  let response=reqwest::Response::from(axum::http::Response::builder().status(206).header("Content-Length","5").header("Content-Range","bytes 5-9/10").body("12345").unwrap());
  assert!(valid_range(&response,5,9,10));assert!(!valid_range(&response,0,4,10));
  let ignored=reqwest::Response::from(axum::http::Response::builder().status(200).header("Content-Length","10").body("0123456789").unwrap());assert!(!valid_range(&ignored,5,9,10));assert!(valid_range(&ignored,0,9,10));
 }
}
