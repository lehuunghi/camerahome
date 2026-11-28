//! Stable camera identity lives in the filename, independently of display-name folders.
pub(crate) struct Clip<'a>{pub camera:&'a str,pub at:i64}
pub(crate) fn parse(path:&str)->Option<Clip<'_>>{
 let p:Vec<_>=path.split('/').collect();if !matches!(p.len(),3|4)||!crate::valid_recording_day(p[0]){return None;}
 let (camera,stamp,offset)=if p.len()==3{
  let folder=p[1];if folder.is_empty()||folder=="."||folder==".."||folder.chars().count()>60||folder.chars().any(|c|c.is_control()||"/\\:*?\"<>|".contains(c)){return None;}
  let (clock,id)=p[2].strip_suffix(".mp4")?.split_once("--")?;
  if clock.len()!=8||!clock.bytes().enumerate().all(|(i,b)|if i==2||i==5{b==b'.'}else{b.is_ascii_digit()}){return None;}
  (id,format!("{} {clock}",p[0]),7*3600)
 }else{
  if p[1].len()!=2||!p[1].bytes().all(|b|b.is_ascii_digit()){return None;}
  let clock=p[3].strip_suffix(".mp4")?;if clock.len()!=5||!clock.bytes().enumerate().all(|(i,b)|if i==2{b==b'.'}else{b.is_ascii_digit()}){return None;}
  (p[2],format!("{} {}.{clock}",p[0],p[1]),0)
 };
 if !crate::camera_id(camera){return None;}
 let at=chrono::NaiveDateTime::parse_from_str(&stamp,"%Y-%m-%d %H.%M.%S").ok()?.and_utc().timestamp()-offset;
 Some(Clip{camera,at})
}
#[cfg(test)]mod tests{use super::*;#[test]fn vietnam_layout_keeps_identity_and_midnight(){let p=parse("2026-11-29/Phòng ngủ/00.01.02--ngu.mp4").unwrap();assert_eq!(p.camera,"ngu");assert_eq!(chrono::DateTime::from_timestamp(p.at,0).unwrap().to_rfc3339(),"2026-11-28T17:01:02+00:00");assert!(parse("2026-11-29/Phòng ngủ/00.01.02--other.mp4").is_some());}#[test]fn unsafe_and_invalid_paths_are_rejected(){for p in ["2026-11-29/../00.01.02--ngu.mp4","2026-11-29/a\\b/00.01.02--ngu.mp4","2026-02-30/Bếp/12.00.00--bep.mp4","2026-11-29/Bếp/25.00.00--bep.mp4","2026-11-29/Bếp/12.00.00--../x.mp4"]{assert!(parse(p).is_none(),"{p}");}}}
