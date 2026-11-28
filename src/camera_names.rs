//! Display names are separate from stable stream IDs, permissions and recording paths.
use crate::{App,accounts::Principal};
use axum::{extract::{State,Extension,Path},http::{HeaderMap,StatusCode},Json};
use serde::Deserialize;
use std::collections::BTreeMap;
use tokio::fs;
type Problem=(StatusCode,&'static str);
const FILE:&str="/app-data/camera-names.json";
pub(crate) fn validate(raw:&str)->Result<String,Problem>{let name=raw.trim();if name.chars().count()>60||raw.chars().any(char::is_control){return Err((StatusCode::BAD_REQUEST,"Tên camera tối đa 60 ký tự và không chứa ký tự điều khiển."));}Ok(name.into())}
pub(crate) async fn read()->Result<BTreeMap<String,String>,Problem>{match fs::read(FILE).await{Ok(raw)=>serde_json::from_slice(&raw).map_err(|_|(StatusCode::INTERNAL_SERVER_ERROR,"Không đọc được tên camera.")),Err(e) if e.kind()==std::io::ErrorKind::NotFound=>Ok(BTreeMap::new()),Err(_)=>Err((StatusCode::INTERNAL_SERVER_ERROR,"Không đọc được tên camera."))}}
pub(crate) fn display(names:&BTreeMap<String,String>,id:&str)->String{names.get(id).filter(|v|!v.is_empty()).cloned().unwrap_or_else(||match id{"bep"=>"Bếp","khach"=>"Phòng khách","ngu"=>"Phòng ngủ",_=>id}.into())}
pub(crate) async fn write(id:&str,name:&str)->Result<(),Problem>{let mut names=read().await?;if name.is_empty(){names.remove(id);}else{names.insert(id.into(),name.into());}let temp=format!("{FILE}.new");use std::os::unix::fs::PermissionsExt;fs::write(&temp,serde_json::to_vec(&names).unwrap()).await.map_err(|_|(StatusCode::INTERNAL_SERVER_ERROR,"Không lưu được tên camera."))?;fs::set_permissions(&temp,std::fs::Permissions::from_mode(0o600)).await.map_err(|_|(StatusCode::INTERNAL_SERVER_ERROR,"Không lưu được tên camera."))?;fs::rename(temp,FILE).await.map_err(|_|(StatusCode::INTERNAL_SERVER_ERROR,"Không lưu được tên camera."))}
#[derive(Deserialize)]pub(crate) struct Edit{name:String}
pub(crate) async fn save(State(app):State<App>,Extension(user):Extension<Principal>,Path(id):Path<String>,headers:HeaderMap,Json(edit):Json<Edit>)->Result<Json<serde_json::Value>,Problem>{
 crate::manage::require_origin(&headers)?;if !user.admin{return Err((StatusCode::FORBIDDEN,"Chỉ admin được đổi tên camera."));}let name=validate(&edit.name)?;
 let _guard=app.management.lock().await;let config=crate::manage::read_config().await?;if !crate::camera_id(&id)||!config["cameras"].get(&id).is_some_and(|v|v.is_object()){return Err((StatusCode::NOT_FOUND,"Không tìm thấy camera."));}
 write(&id,&name).await?;Ok(Json(serde_json::json!({"id":id,"name":display(&read().await?,&id)})))
}
#[cfg(test)]mod tests{use super::*;#[test]fn unicode_names_are_trimmed_and_limited(){assert_eq!(validate("  Phòng của bé  ").unwrap(),"Phòng của bé");assert!(validate(&"ế".repeat(60)).is_ok());assert!(validate(&"ế".repeat(61)).is_err());assert!(validate("camera\nnew").is_err());assert_eq!(validate(" ").unwrap(),"");}#[test]fn aliases_never_change_ids_or_default_names(){let mut names=BTreeMap::new();names.insert("ngu".into(),"Em bé".into());assert_eq!(display(&names,"ngu"),"Em bé");assert_eq!(display(&names,"bep"),"Bếp");assert_eq!(display(&names,"Cuu"),"Cuu");}}
