//! DIEPTHAO ID login. Local camera permissions are never inferred from profile claims.
use crate::{accounts, App};
use axum::{extract::{Query, State}, http::{header, HeaderMap, StatusCode}, response::{IntoResponse, Redirect, Response}, routing::{get, post}, Json, Router};
use openidconnect::{core::{CoreClient, CoreProviderMetadata, CoreResponseType}, reqwest::async_http_client, AuthenticationFlow, AuthorizationCode, ClientId, ClientSecret, CsrfToken, IssuerUrl, Nonce, PkceCodeChallenge, PkceCodeVerifier, RedirectUrl, Scope};
use serde::{Deserialize, Serialize};
use serde_json::json;
use std::{collections::BTreeMap, sync::LazyLock, time::{Duration, Instant}};
use tokio::sync::Mutex;

const ISSUER: &str = "https://id.diepthao.net";
const FILE: &str = "/app-data/diepthao-id.json";
const COOKIE: &str = "__Host-camerahome-oidc";
type Problem = (StatusCode, &'static str);
fn failed() -> Problem {(StatusCode::BAD_REQUEST,"Đăng nhập DIEPTHAO ID chưa hoàn tất. Hãy quay lại trang đăng nhập và thử lại.")}
#[derive(Default, Clone, PartialEq, Serialize, Deserialize)]
#[serde(default)]
struct Config {enabled:bool, client_id:String, client_secret:String, bindings:BTreeMap<String,String>}
struct Pending {at:Instant, config:Config, client:CoreClient, nonce:Nonce, verifier:PkceCodeVerifier}
static PENDING:LazyLock<Mutex<BTreeMap<String,Pending>>>=LazyLock::new(Default::default);
static NETWORK:tokio::sync::Semaphore=tokio::sync::Semaphore::const_new(4);

async fn config()->Result<Config,Problem>{
    match tokio::fs::read(FILE).await {
        Ok(raw)=>serde_json::from_slice(&raw).map_err(|_|(StatusCode::INTERNAL_SERVER_ERROR,"Không đọc được cấu hình DIEPTHAO ID.")),
        Err(e) if e.kind()==std::io::ErrorKind::NotFound=>Ok(Config::default()),
        Err(_)=>Err((StatusCode::INTERNAL_SERVER_ERROR,"Không đọc được cấu hình DIEPTHAO ID."))
    }
}
fn callback_url()->Result<String,Problem>{
    let origin=std::env::var("PUBLIC_ORIGIN").unwrap_or_else(|_|"https://camera.nghi.org".into());
    let url=reqwest::Url::parse(&origin).map_err(|_|failed())?;
    if url.scheme()!="https" || url.host_str().is_none() || !url.username().is_empty() || url.password().is_some() || url.query().is_some() || url.fragment().is_some() || url.path()!="/" {return Err(failed());}
    Ok(format!("{}/auth/diepthao/callback",origin.trim_end_matches('/')))
}
pub async fn enabled()->bool {config().await.is_ok_and(|c|c.enabled&&!c.client_id.is_empty())}
pub fn routes()->Router<App>{Router::new()
    .route("/auth/diepthao/start",post(start))
    .route("/auth/diepthao/callback",get(callback))
    .route("/api/auth/diepthao",get(settings).post(save))}
async fn settings()->Result<Response,Problem>{
    let c=config().await?;
    Ok(([(header::CACHE_CONTROL,"no-store")],Json(json!({"enabled":c.enabled,"issuer":ISSUER,"client_id":c.client_id,"secret_configured":!c.client_secret.is_empty(),"callback_url":callback_url()?,"bindings":c.bindings}))).into_response())
}
#[derive(Deserialize)]
struct SaveInput {#[serde(flatten)] config:Config, #[serde(default)] clear_secret:bool}
async fn save(State(app):State<App>,headers:HeaderMap,Json(input):Json<SaveInput>)->Result<StatusCode,Problem>{
    crate::manage::require_origin(&headers)?;
    let _lock=app.management.lock().await;
    let mut c=input.config;
    let old=config().await?;
    c.client_id=c.client_id.trim().to_owned();
    if c.client_secret.is_empty()&&!input.clear_secret{c.client_secret=old.client_secret;}
    if c.client_id.len()>256 || c.client_id.chars().any(char::is_control) || c.client_secret.len()>2048 || c.bindings.len()>100 || (c.enabled&&c.client_id.is_empty()) {return Err(failed());}
    for (sub,user) in &c.bindings {
        if sub.is_empty() || sub.len()>255 || sub.chars().any(char::is_control) || !accounts::sso_user_allowed(user).await {return Err((StatusCode::BAD_REQUEST,"Liên kết cần sub chính xác và một tài khoản CameraHome đang được bật."));}
    }
    callback_url()?;
    accounts::atomic_write(FILE,&serde_json::to_vec(&c).map_err(|_|failed())?,0o600,None).await?;
    PENDING.lock().await.clear();
    // Revoke old local sessions when the trust or subject mapping changes.
    accounts::revoke_all().await?;
    Ok(StatusCode::NO_CONTENT)
}
fn flow_cookie(state:&str,max_age:u32)->String {format!("{COOKIE}={state}; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age={max_age}")}
fn cookie(headers:&HeaderMap)->Option<&str>{headers.get(header::COOKIE)?.to_str().ok()?.split(';').find_map(|part|{let(k,v)=part.trim().split_once('=')?;(k==COOKIE).then_some(v)})}
async fn discover(c:&Config)->Result<CoreClient,Problem>{
    let metadata=tokio::time::timeout(Duration::from_secs(20),CoreProviderMetadata::discover_async(IssuerUrl::new(ISSUER.into()).map_err(|_|failed())?,async_http_client)).await.map_err(|_|failed())?.map_err(|_|failed())?;
    // This installation uses endpoints on the same HTTPS identity host.
    for endpoint in [metadata.authorization_endpoint().as_str(),metadata.jwks_uri().as_str(),metadata.token_endpoint().ok_or_else(failed)?.as_str()] {
        let url=reqwest::Url::parse(endpoint).map_err(|_|failed())?;
        if url.scheme()!="https" || url.host_str()!=Some("id.diepthao.net") || !url.username().is_empty() || url.password().is_some(){return Err(failed());}
    }
    Ok(CoreClient::from_provider_metadata(metadata,ClientId::new(c.client_id.clone()),(!c.client_secret.is_empty()).then(||ClientSecret::new(c.client_secret.clone())))
        .set_redirect_uri(RedirectUrl::new(callback_url()?).map_err(|_|failed())?))
}
async fn start(headers:HeaderMap)->Result<Response,Problem>{
    crate::manage::require_origin(&headers)?;
    let c=config().await?;
    if !c.enabled || c.client_id.is_empty(){return Err((StatusCode::SERVICE_UNAVAILABLE,"Chưa bật đăng nhập DIEPTHAO ID."));}
    let _slot=NETWORK.try_acquire().map_err(|_|(StatusCode::TOO_MANY_REQUESTS,"Hãy thử đăng nhập lại sau vài giây."))?;
    let client=discover(&c).await?;
    let (challenge,verifier)=PkceCodeChallenge::new_random_sha256();
    let(url,state,nonce)=client.authorize_url(AuthenticationFlow::<CoreResponseType>::AuthorizationCode,CsrfToken::new_random,Nonce::new_random)
        .add_scope(Scope::new("profile".into())).set_pkce_challenge(challenge).url();
    let mut items=PENDING.lock().await;
    items.retain(|_,p|p.at.elapsed()<Duration::from_secs(600));
    if items.len()>=512{return Err((StatusCode::TOO_MANY_REQUESTS,"Hãy thử đăng nhập lại sau."));}
    items.insert(state.secret().clone(),Pending{at:Instant::now(),config:c,client,nonce,verifier});
    let mut response=Redirect::to(url.as_str()).into_response();
    response.headers_mut().insert(header::SET_COOKIE,flow_cookie(state.secret(),600).parse().map_err(|_|failed())?);
    response.headers_mut().insert(header::CACHE_CONTROL,"no-store".parse().unwrap());
    response.headers_mut().insert(header::REFERRER_POLICY,"no-referrer".parse().unwrap());
    Ok(response)
}
#[derive(Deserialize)]
struct Callback {state:Option<String>,code:Option<String>,error:Option<String>}
fn matches_state(headers:&HeaderMap,state:&str)->bool {state.len()<=256&&cookie(headers).is_some_and(|v|accounts::equal(v,state))}
async fn finish(headers:HeaderMap,q:Callback)->Result<Response,Problem>{
    let state=q.state.as_deref().ok_or_else(failed)?;
    if !matches_state(&headers,state){return Err(failed());}
    let p=PENDING.lock().await.remove(state).ok_or_else(failed)?;
    if p.at.elapsed()>=Duration::from_secs(600) || q.error.is_some() || config().await?!=p.config || !p.config.enabled {return Err(failed());}
    let code=q.code.filter(|code|!code.is_empty()&&code.len()<=8192).ok_or_else(failed)?;
    let _slot=NETWORK.try_acquire().map_err(|_|(StatusCode::TOO_MANY_REQUESTS,"Hãy thử đăng nhập lại sau vài giây."))?;
    let token=tokio::time::timeout(Duration::from_secs(20),p.client.exchange_code(AuthorizationCode::new(code)).set_pkce_verifier(p.verifier).request_async(async_http_client)).await.map_err(|_|failed())?.map_err(|_|failed())?;
    let id=token.extra_fields().id_token().ok_or_else(failed)?;
    let verifier=p.client.id_token_verifier();
    let claims=id.claims(&verifier,&p.nonce).map_err(|_|failed())?;
    let Some(user)=p.config.bindings.get(claims.subject().as_str()) else {
        return Ok((StatusCode::FORBIDDEN,format!("Tài khoản DIEPTHAO ID chưa được liên kết. Gửi mã sub sau cho quản trị viên CameraHome để được cấp quyền: {}",claims.subject().as_str())).into_response());
    };
    // Serialize with account/config edits so a concurrent revocation cannot issue a new session.
    if !accounts::sso_user_allowed(user).await || config().await?!=p.config {return Err(failed());}
    let mut response=accounts::create_session(&headers,user.clone()).await?;
    *response.status_mut()=StatusCode::SEE_OTHER;
    response.headers_mut().insert(header::LOCATION,"/".parse().unwrap());
    Ok(response)
}
async fn callback(State(app):State<App>,headers:HeaderMap,Query(q):Query<Callback>)->Response{
    let _lock=app.management.lock().await;
    let mut response=match finish(headers,q).await{Ok(response)=>response,Err((status,message))=>(status,message).into_response()};
    response.headers_mut().append(header::SET_COOKIE,flow_cookie("",0).parse().unwrap());
    response.headers_mut().insert(header::CACHE_CONTROL,"no-store".parse().unwrap());
    response.headers_mut().insert(header::REFERRER_POLICY,"no-referrer".parse().unwrap());
    response
}

#[cfg(test)]mod tests{
    use super::*;
    use openidconnect::{core::{CoreIdToken,CoreIdTokenClaims,CoreIdTokenVerifier,CoreJsonWebKeySet,CoreRsaPrivateSigningKey,CoreJwsSigningAlgorithm},Audience,PrivateSigningKey,StandardClaims,SubjectIdentifier};
    #[test]fn signed_tokens_require_correct_issuer_audience_nonce_and_expiry(){
        // Disposable test key, never a production credential.
        let generated=std::process::Command::new("openssl").args(["genrsa","-traditional","2048"]).output().unwrap();
        assert!(generated.status.success());
        let key=CoreRsaPrivateSigningKey::from_pem(std::str::from_utf8(&generated.stdout).unwrap(),None).unwrap();
        let issuer=IssuerUrl::new(ISSUER.into()).unwrap();
        let verifier=CoreIdTokenVerifier::new_public_client(ClientId::new("camera-client".into()),issuer.clone(),CoreJsonWebKeySet::new(vec![key.as_verification_key()]));
        let nonce=Nonce::new("browser-nonce".into());
        for (iss,aud,n,seconds,valid) in [(ISSUER,"camera-client","browser-nonce",300,true),("https://wrong.example","camera-client","browser-nonce",300,false),(ISSUER,"other-client","browser-nonce",300,false),(ISSUER,"camera-client","wrong-nonce",300,false),(ISSUER,"camera-client","browser-nonce",-300,false)] {
            let claims=CoreIdTokenClaims::new(IssuerUrl::new(iss.into()).unwrap(),vec![Audience::new(aud.into())],chrono::Utc::now()+chrono::Duration::seconds(seconds),chrono::Utc::now(),StandardClaims::new(SubjectIdentifier::new("stable-sub".into())),Default::default()).set_nonce(Some(Nonce::new(n.into())));
            let token=CoreIdToken::new(claims,&key,CoreJwsSigningAlgorithm::RsaSsaPkcs1V15Sha256,None,None).unwrap();
            assert_eq!(token.claims(&verifier,&nonce).is_ok(),valid);
            let no_keys=CoreIdTokenVerifier::new_public_client(ClientId::new("camera-client".into()),issuer.clone(),CoreJsonWebKeySet::new(vec![]));
            assert!(token.claims(&no_keys,&nonce).is_err());
        }
    }
    #[test]fn callback_requires_the_same_browser_state(){
        let mut h=HeaderMap::new();
        assert!(!matches_state(&h,"state"));
        h.insert(header::COOKIE,format!("{COOKIE}=correct").parse().unwrap());
        assert!(matches_state(&h,"correct"));assert!(!matches_state(&h,"wrong"));
    }
    #[test]fn mapping_never_uses_email_or_username(){
        let c=Config{bindings:BTreeMap::from([("immutable-sub".into(),"viewer".into())]),..Default::default()};
        assert_eq!(c.bindings.get("immutable-sub").map(String::as_str),Some("viewer"));
        assert!(c.bindings.get("viewer").is_none());assert!(c.bindings.get("admin@example.com").is_none());
    }
}
