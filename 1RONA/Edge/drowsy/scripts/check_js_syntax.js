// 프론트엔드 브리지의 구문을 검사한다. 이 장비에는 node 가 없고 gjs 만 있다.
//
//   gjs scripts/check_js_syntax.js frontend_pcm/frontend-bridge.js
//
// 브리지에 구문 오류가 하나 있으면 파일 전체가 로드되지 않는다. GPS 전송,
// 캘리브레이션 동기화, 네이티브 브리지가 통째로 죽고 증상은 "폰에서 아무것도
// 안 된다"로만 보여서 원인 찾기가 어렵다. 편집 후 반드시 돌린다.
// 브라우저 전용 전역이 없어도 "구문"만 검사한다.
const path = ARGV[0];
const [ok, bytes] = imports.gi.GLib.file_get_contents(path);
const src = imports.byteArray.toString(bytes);
try {
  // Function 생성자는 본문을 파싱만 하고 실행하지 않는다.
  new Function(src);
  print("구문 OK  (" + src.length + " bytes)");
} catch (e) {
  print("구문 오류: " + e.message);
  imports.system.exit(1);
}
