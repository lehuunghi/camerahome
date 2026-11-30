//! Authenticated microphone tunnel; no public media ports or microphone recordings.
use crate::{App,camera_id,accounts::{Principal,still_allowed_talk},manage};
use axum::{extract::{State,Path,Extension,ws::{WebSocketUpgrade,WebSocket,Message}},http::{HeaderMap,StatusCode},response::Response,routing::get,Json,Router};
use futures_util::{SinkExt,StreamExt};
use serde::Deserialize;
use sha2::{Sha256,Digest};
use serde_json::{json,Value};
use std::time::Duration;
use tokio::time;
use tokio_tungstenite::tungstenite::Message as Upstream;
type Problem=(StatusCode,&'static str);
fn unavailable()->Problem{(StatusCode::BAD_GATEWAY,"Chưa kết nối được dịch vụ đàm thoại.")}
pub fn routes()->Router<App>{Router::new()
    .route("/api/talk/{id}",get(info))
    .route("/api/talk/{id}/stream",get(stream))
    .route("/api/cameras/{id}/talk/config",get(settings).post(configure))}
async fn info(State(app):State<App>,Path(id):Path<String>)->Result<Json<Value>,Problem>{
    if !camera_id(&id){return Err((StatusCode::BAD_REQUEST,"Camera không hợp lệ."));}
    let response=app.client.get(format!("{}/api/{id}/talk",app.frigate)).timeout(Duration::from_secs(12)).send().await.map_err(|_|unavailable())?;
    if !response.status().is_success(){return Err(unavailable());}
    Ok(Json(response.json().await.map_err(|_|unavailable())?))
}
async fn settings(Extension(user):Extension<Principal>,Path(id):Path<String>)->Result<Json<Value>,Problem>{
    if !user.admin{return Err((StatusCode::FORBIDDEN,"Chỉ quản trị được cấu hình đàm thoại."));}
    let cfg=manage::read_config().await?;
    if !camera_id(&id)||manage::camera_source(&cfg,&id).is_none(){return Err((StatusCode::NOT_FOUND,"Không tìm thấy camera."));}
    Ok(Json(json!({"configured":cfg["go2rtc"]["streams"].get(format!("{id}__talk")).is_some()})))
}
#[derive(Deserialize)]struct Config{password_hash:Option<String>,password:Option<String>,#[serde(default)]remove:bool}
fn valid_hash(hash:&str)->bool{(hash.len()==64 || hash.len()==32) && hash.bytes().all(|b|b.is_ascii_hexdigit())}
async fn configure(State(app):State<App>,Extension(user):Extension<Principal>,Path(id):Path<String>,headers:HeaderMap,Json(input):Json<Config>)->Result<Json<Value>,Problem>{
    manage::require_origin(&headers)?;
    if !user.admin{return Err((StatusCode::FORBIDDEN,"Chỉ quản trị được cấu hình đàm thoại."));}
    if !camera_id(&id){return Err((StatusCode::BAD_REQUEST,"Camera không hợp lệ."));}
    let _guard=app.management.lock().await;
    let mut cfg=manage::read_config().await?;
    let source=manage::camera_source(&cfg,&id).ok_or((StatusCode::NOT_FOUND,"Không tìm thấy camera."))?;
    let host=reqwest::Url::parse(source).ok().and_then(|u|u.host_str().map(str::to_owned)).ok_or(unavailable())?;
    let streams=cfg["go2rtc"]["streams"].as_object_mut().ok_or(unavailable())?;
    let name=format!("{id}__talk");
    if input.remove{streams.remove(&name);}else{
        let hashes=if let Some(password)=input.password.as_deref().filter(|s|!s.is_empty() && s.len()<=300){
            vec![format!("{:X}",Sha256::digest(password.as_bytes())),format!("{:X}",md5::compute(password.as_bytes()))]
        }else{vec![input.password_hash.as_deref().filter(|s|valid_hash(s)).ok_or((StatusCode::BAD_REQUEST,"Khóa đàm thoại không hợp lệ."))?.to_ascii_uppercase()]};
        streams.insert(name,json!(hashes.iter().map(|hash|format!("tapo://admin:{hash}@{host}#media=audio")).collect::<Vec<_>>()));
    }
    manage::save_config(&app,&cfg).await?;
    Ok(Json(json!({"configured":!input.remove})))
}
async fn stream(State(app):State<App>,Extension(user):Extension<Principal>,Path(id):Path<String>,headers:HeaderMap,ws:WebSocketUpgrade)->Result<Response,Problem>{
    manage::require_origin(&headers)?;
    if !camera_id(&id)||!still_allowed_talk(&user,&id).await{return Err((StatusCode::FORBIDDEN,"Không có quyền đàm thoại với camera này."));}
    let url=format!("{}/api/{id}/talk/stream",app.frigate.replacen("http://","ws://",1));
    Ok(ws.max_message_size(3200).max_frame_size(3200).on_upgrade(move|socket|session(socket,url,user,id)))
}
async fn session(mut socket:WebSocket,url:String,user:Principal,id:String){
    let Ok(Ok((mut upstream,_)))=time::timeout(Duration::from_secs(12),tokio_tungstenite::connect_async(url)).await else{
        let _=socket.send(Message::Text(json!({"type":"error","message":"Camera chưa sẵn sàng hoặc đang có người đàm thoại."}).to_string().into())).await;return;
    };
    let mut check=time::interval(Duration::from_secs(3));
    loop{tokio::select!{
        _=check.tick()=>{if !still_allowed_talk(&user,&id).await{break;}}
        browser=socket.recv()=>{match browser{
            Some(Ok(Message::Binary(data))) if !data.is_empty() && data.len()<=3200 && data.len()%2==0=>{if !matches!(time::timeout(Duration::from_secs(3),upstream.send(Upstream::Binary(data))).await,Ok(Ok(_))){break;}}
            Some(Ok(Message::Ping(_)|Message::Pong(_)))=>{},
            _=>break,
        }}
        server=upstream.next()=>{match server{
            Some(Ok(Upstream::Text(text)))=>{
                let Ok(data)=serde_json::from_str::<Value>(&text)else{break;};
                let output=match data["type"].as_str(){Some("accept")=>json!({"type":"accept"}),Some("ready")=>json!({"type":"ready"}),Some("error")=>json!({"type":"error","message":"Camera chưa nhận được âm thanh. Thử kết nối lại đàm thoại."}),_=>continue};
                if socket.send(Message::Text(output.to_string().into())).await.is_err(){break;}
            },
            Some(Ok(Upstream::Ping(_)|Upstream::Pong(_)))=>{},_=>break,
        }}
    }}
    let _=time::timeout(Duration::from_secs(2),upstream.close(None)).await;
}
#[cfg(test)]mod tests{
 use super::*;
 #[test]fn hashes_cannot_contain_url_or_command_fragments(){
    assert!(valid_hash(&"aB09".repeat(16)));assert!(!valid_hash(&"g".repeat(64)));assert!(!valid_hash(""));assert!(!valid_hash(&format!("{}@evil", "a".repeat(59))));
 }
}
