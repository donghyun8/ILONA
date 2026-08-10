#!/usr/bin/env python3
"""Replace the demo driver with the Orin bridge in a built Vue dist.

The frontend source repository is not present on Orin, so this deterministic
post-build step keeps a received dist deployable without hand-editing a
minified bundle. It fails closed if the expected demo build signature changes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path


BACKEND_PATTERN = re.compile(
    r'(?P<risk>\w+)=\{0:"NORMAL",1:"CAUTION",2:"HIGH",3:"CRITICAL"\};'
    r'class (?P<backend>\w+)\{.*?\}'
    r'function (?P<factory>\w+)\(\)\{return new (?P=backend)\}',
    re.DOTALL,
)

REST_MODAL_PATTERN = re.compile(
    r'i=\{name:"여주 휴게소",facilities:"식당 · 주유소 · 화장실",'
    r'distance:"2\.4km",eta:"3분"\};'
    r'function o\(\)\{n\.dismissAlert\(\)\}'
)
CALIBRATION_TIMER = (
    'function v(){a.value=0,o&&clearInterval(o),o=setInterval(()=>{'
    'a.value=Math.min(360,a.value+4),a.value>=360&&('
    'o&&clearInterval(o),setTimeout(()=>x.push("/main"),900))},70)}'
)
CALIBRATION_RUNTIME_SYNC = (
    'function v(){a.value=0,o&&clearInterval(o),'
    'fetch("/api/session/start",{method:"POST",cache:"no-store"}).catch(()=>{}),'
    'o=setInterval(async()=>{try{'
    'const l=await fetch("/api/health",{cache:"no-store"}).then(m=>m.json()),'
    't=l.calibration;if(!t)return;if(t.done){a.value=360,o&&clearInterval(o),'
    'setTimeout(()=>x.push("/main"),900);return}'
    'const n=Math.max(1,Number(t.total_steps||2)),'
    's=Math.max(0,Number(t.step||0)),'
    'r=t.remaining_sec==null?0:Math.max(0,Math.min(1,'
    '(5-Number(t.remaining_sec))/5));'
    'a.value=Math.min(359,Math.round(360*(s+r)/n))}catch{}},250)}'
)
CALIBRATION_GUIDE_OUTER_COMPACT = 'J={class:"relative w-[78%] aspect-square"}'
CALIBRATION_GUIDE_OUTER_WIDE = 'J={class:"relative w-[92%] aspect-square"}'
CALIBRATION_GUIDE_OUTER_HIDDEN = 'J={class:"relative w-[92%] aspect-square hidden"}'
CALIBRATION_GUIDE_FACE_COMPACT = 'w-[46%] aspect-[4/5]'
CALIBRATION_GUIDE_FACE_INTERMEDIATE = 'w-[76%] aspect-[3/4]'
CALIBRATION_GUIDE_FACE_WIDE = 'w-[96%] aspect-[3/4]'
CALIBRATION_GUIDE_FACE_HIDDEN = 'w-[96%] aspect-[3/4] hidden'
AUTO_REST_STAGE = (
    'function D(B){c.value=B===3?"escalate":'
    'B===2?"rest":"detected",w(B)}'
)
MANUAL_REST_STAGE = (
    'function D(B){c.value=B===3?"escalate":"detected",w(B)}'
)
STICKY_ALERT_RESET = (
    'te.riskLevel===0?u=0:te.riskLevel>u&&'
)
DISMISS_ALERT_ON_LEVEL_ZERO = (
    'te.riskLevel===0?(u=0,c.value="none"):te.riskLevel>u&&'
)


def bridge_source(risk: str, backend: str, factory: str) -> str:
    return f'''{risk}={{0:"NORMAL",1:"CAUTION",2:"HIGH",3:"CRITICAL"}};
class {backend}{{
constructor(){{
this.driverCbs=new Set;this.systemCbs=new Set;this.running=false;
this.startedAt=Date.now();this.serverOnline=false;this.deviceReady=false;
this.driver=null;this.intervention="LEVEL_0";this.socket=null;
this.audioSocket=null;this.reconnectTimer=null;this.audioReconnectTimer=null;
this.pendingAudio=null;this.audioContext=null;this.currentSource=null;
this.currentAudio=null;this.locationWatch=null;this.lastLocation=null;
this.connect();this.connectAudio();this.startLocation()
}}
onDriverState(t){{this.driverCbs.add(t);this.driver&&t(this.driver);return()=>this.driverCbs.delete(t)}}
onSystemStatus(t){{this.systemCbs.add(t);t(this.buildSystemStatus());return()=>this.systemCbs.delete(t)}}
start(){{this.running=true;this.startedAt=Date.now();this.ensureAudio();this.driver&&this.emitDriver();this.emitSystem()}}
stop(){{this.running=false;this.emitSystem()}}
dispose(){{
this.running=false;this.reconnectTimer&&clearTimeout(this.reconnectTimer);
this.audioReconnectTimer&&clearTimeout(this.audioReconnectTimer);
this.socket&&this.socket.close();this.audioSocket&&this.audioSocket.close();
this.locationWatch!==null&&navigator.geolocation&&navigator.geolocation.clearWatch(this.locationWatch);
this.driverCbs.clear();this.systemCbs.clear()
}}
wsUrl(t){{return`${{location.protocol==="https:"?"wss":"ws"}}://${{location.host}}${{t}}`}}
connect(){{
if(this.socket&&(this.socket.readyState===0||this.socket.readyState===1))return;
const t=new WebSocket(this.wsUrl("/ws/orin"));this.socket=t;
t.onopen=()=>{{this.deviceReady=true;this.serverOnline=true;this.emitSystem();this.lastLocation&&this.sendLocation(this.lastLocation)}};
t.onmessage=n=>{{try{{const s=JSON.parse(n.data);s.type==="event"||this.applySnapshot(s)}}catch(s){{console.error("Orin state parse failed",s)}}}};
t.onerror=()=>{{this.serverOnline=false;this.emitSystem()}};
t.onclose=()=>{{this.deviceReady=false;this.serverOnline=false;this.emitSystem();this.reconnectTimer=setTimeout(()=>this.connect(),1e3)}}
}}
applySnapshot(t){{
const n=t.detector||null,s=Math.max(0,Math.min(3,Number(((t.control==null?void 0:t.control.intervention_count)??0))));
const r=Math.max(0,Math.min(100,Number((n==null?void 0:n.drowsy_ratio)??0)*100));
this.driver={{riskLevel:s,riskLabel:{risk}[s]||"NORMAL",
drowsinessScore:Math.round(Math.max(r,[5,45,75,92][s]||0)),
faceStatus:(n==null?void 0:n.face_found)?"DETECTED":"UNDETECTED",
drivingSeconds:Math.floor((Date.now()-this.startedAt)/1e3),
signals:{{perclos:Number((n==null?void 0:n.perclos)??0),
ear:Number((n==null?void 0:n.ear)??0),mar:Number((n==null?void 0:n.mar)??0),
headDown:Boolean((n==null?void 0:n.nod_active)??(n==null?void 0:n.occluded_head_drop)),
yawning:Boolean(n==null?void 0:n.yawning)}},timestamp:Date.now()}};
this.intervention=(t.control==null?void 0:t.control.management_active)?"MANAGEMENT":"IDLE";
this.deviceReady=Boolean((t.pipeline==null?void 0:t.pipeline.detector_running)&&!(t.pipeline==null?void 0:t.pipeline.detector_error));
this.serverOnline=true;this.applyRestArea(t);if(this.running)this.emitDriver();this.emitSystem()
}}
applyRestArea(t){{
const l=t==null?void 0:t.location;
const raw=(t==null?void 0:t.recommended_rest_place)??(t==null?void 0:t.rest_area)??(t==null?void 0:t.restArea)??(l==null?void 0:l.recommended_rest_place)??(l==null?void 0:l.nearest_rest_area)??(l==null?void 0:l.latest_server_response);
if(!raw)return;
const root=raw.data??raw.result??raw;
const p=root.restArea??root.rest_area??root.nearestRestArea??root.nearest_rest_area??root.shelter??root.drowsyShelter??root;
if(!p||typeof p!=="object")return;
const target=window.__ILONA_REST_AREA__||(window.__ILONA_REST_AREA__={{name:"졸음쉼터 조회 중",facilities:"",distance:"-",eta:"-"}});
const meters=Number(p.roadDistanceMeters??p.distanceMeters??p.straightDistanceMeters??p.distance_m??p.distance);
const minutes=Number(p.etaMinutes??p.durationMinutes??p.duration_min);
const facilities=Array.isArray(p.facilities)?p.facilities.join(" · "):p.facilities??(Array.isArray(p.reasons)?p.reasons.join(" · "):void 0);
Object.assign(target,{{
name:p.name??p.restAreaName??p.rest_area_name??p.shelterName??target.name,
facilities:facilities??target.facilities,
distance:p.distanceText??p.distance_text??(Number.isFinite(meters)?meters>=1e3?`${{(meters/1e3).toFixed(1)}}km`:`${{Math.round(meters)}}m`:target.distance),
eta:p.etaText??p.eta_text??p.durationText??(Number.isFinite(minutes)?`${{Math.round(minutes)}}분`:target.eta),
latitude:p.latitude??p.lat??target.latitude,
longitude:p.longitude??p.lng??p.lon??target.longitude
}});
window.dispatchEvent(new CustomEvent("ilona-rest-area-updated",{{detail:target}}))
}}
buildSystemStatus(){{return{{device:this.deviceReady?"CONNECTED":"CONNECTING",serverOnline:this.serverOnline,intervention:this.intervention&&this.intervention!=="LEVEL_0"?"WARN":"IDLE"}}}}
emitDriver(){{this.driver&&this.driverCbs.forEach(t=>t(this.driver))}}
emitSystem(){{const t=this.buildSystemStatus();this.systemCbs.forEach(n=>n(t))}}
setServerOnline(t){{this.serverOnline=t;this.emitSystem()}}
send(t){{this.socket&&this.socket.readyState===1&&this.socket.send(JSON.stringify(t))}}
startLocation(){{
if(!navigator.geolocation)return;
this.locationWatch=navigator.geolocation.watchPosition(
t=>{{const n={{latitude:t.coords.latitude,longitude:t.coords.longitude,
recordedAt:new Date(t.timestamp).toISOString(),accuracy_m:t.coords.accuracy,
speed_mps:t.coords.speed,bearing_deg:t.coords.heading}};this.lastLocation=n;this.sendLocation(n)}},
t=>console.warn("Phone GPS unavailable",t),
{{enableHighAccuracy:true,maximumAge:1e3,timeout:5e3}})
}}
sendLocation(t){{this.send({{type:"location",id:`gps-${{Date.now()}}`,location:t}})}}
ensureAudio(){{
const t=window.AudioContext||window.webkitAudioContext;
t&&(this.audioContext||(this.audioContext=new t),this.audioContext.state==="suspended"&&this.audioContext.resume().catch(()=>{{}}))
}}
connectAudio(){{
if(this.audioSocket&&(this.audioSocket.readyState===0||this.audioSocket.readyState===1))return;
const t=new WebSocket(this.wsUrl("/ws/audio"));this.audioSocket=t;t.binaryType="arraybuffer";
t.onmessage=n=>{{if(typeof n.data==="string"){{try{{const s=JSON.parse(n.data);s.type==="voice_audio"&&(this.pendingAudio=s,s.interrupt&&this.interruptAudio())}}catch(s){{console.error("Orin audio metadata failed",s)}}}}else if(this.pendingAudio){{const s=this.pendingAudio;this.pendingAudio=null;this.playAudio(s,n.data)}}}};
t.onclose=()=>{{this.audioReconnectTimer=setTimeout(()=>this.connectAudio(),1e3)}}
}}
interruptAudio(){{
if(this.currentSource&&this.currentAudio){{const t=this.currentAudio;this.currentSource.onended=null;
try{{this.currentSource.stop()}}catch(n){{}}
this.send({{type:"audio_ended",event_id:t.event_id,kind:t.kind,interrupted:true}});
this.currentSource=null;this.currentAudio=null}}
}}
async playAudio(t,n){{
this.ensureAudio();this.send({{type:"audio_received",event_id:t.event_id,kind:t.kind,trace_id:t.trace_id}});
if(!this.audioContext)return;
try{{const s=performance.now(),r=await this.audioContext.decodeAudioData(n.slice(0)),i=performance.now(),o=this.audioContext.createBufferSource();
this.interruptAudio();o.buffer=r;o.connect(this.audioContext.destination);this.currentSource=o;this.currentAudio=t;
this.send({{type:"audio_decoded",event_id:t.event_id,kind:t.kind,trace_id:t.trace_id,phone_queue_wait_ms:0,phone_decode_ms:i-s}});
o.onended=()=>{{if(this.currentSource===o){{this.send({{type:"audio_ended",event_id:t.event_id,kind:t.kind,interrupted:false}});this.currentSource=null;this.currentAudio=null}}}};
o.start();this.send({{type:"audio_ack",event_id:t.event_id,kind:t.kind,trace_id:t.trace_id,phone_queue_wait_ms:0,phone_decode_ms:i-s,phone_received_to_play_start_ms:performance.now()-s}})
}}catch(s){{console.error("Orin audio playback failed",s);this.send({{type:"audio_ended",event_id:t.event_id,kind:t.kind,interrupted:true}})}}
}}
}}
function {factory}(){{return new {backend}}}'''


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def patch_calibration_bundle(dist: Path) -> dict[str, object]:
    candidates = sorted((dist / "assets").glob("CalibrationView-*.js"))
    if len(candidates) != 1:
        raise SystemExit(
            "expected exactly one CalibrationView bundle, "
            f"found {len(candidates)}"
        )
    bundle_path = candidates[0]
    source = bundle_path.read_text(encoding="utf-8")
    original_sha = sha256(bundle_path)
    changed = False
    if CALIBRATION_RUNTIME_SYNC in source:
        replacement_count = 0
    else:
        replacement_count = source.count(CALIBRATION_TIMER)
        if replacement_count != 1:
            raise SystemExit(
                "known calibration timer signature not found; "
                "refusing to patch"
            )
        source = source.replace(
            CALIBRATION_TIMER,
            CALIBRATION_RUNTIME_SYNC,
            1,
        )
        changed = True

    guide_replacement_count = 0
    if CALIBRATION_GUIDE_OUTER_HIDDEN not in source:
        outer_candidates = (
            source.count(CALIBRATION_GUIDE_OUTER_COMPACT)
            + source.count(CALIBRATION_GUIDE_OUTER_WIDE)
        )
        if outer_candidates != 1:
            raise SystemExit(
                "known calibration outer guide signature not found; refusing to patch"
            )
        for old_outer in (
            CALIBRATION_GUIDE_OUTER_COMPACT,
            CALIBRATION_GUIDE_OUTER_WIDE,
        ):
            if old_outer in source:
                source = source.replace(
                    old_outer,
                    CALIBRATION_GUIDE_OUTER_HIDDEN,
                    1,
                )
                break
        guide_replacement_count += 1
        changed = True

    old_guide_copy = "마커를 따라 고개를 한 바퀴 돌리세요"
    new_guide_copy = "화면 안에서 고개를 천천히 돌리세요"
    if new_guide_copy not in source:
        copy_count = source.count(old_guide_copy)
        if copy_count != 1:
            raise SystemExit(
                "known calibration guide copy not found; refusing to patch"
            )
        source = source.replace(old_guide_copy, new_guide_copy, 1)
        guide_replacement_count += 1
        changed = True
    if CALIBRATION_GUIDE_FACE_HIDDEN not in source:
        face_candidates = (
            source.count(CALIBRATION_GUIDE_FACE_COMPACT)
            + source.count(CALIBRATION_GUIDE_FACE_INTERMEDIATE)
            + source.count(CALIBRATION_GUIDE_FACE_WIDE)
        )
        if face_candidates != 1:
            raise SystemExit(
                "known calibration face guide signature not found; refusing to patch"
            )
        for old_guide in (
            CALIBRATION_GUIDE_FACE_COMPACT,
            CALIBRATION_GUIDE_FACE_INTERMEDIATE,
            CALIBRATION_GUIDE_FACE_WIDE,
        ):
            if old_guide in source:
                source = source.replace(
                    old_guide,
                    CALIBRATION_GUIDE_FACE_HIDDEN,
                    1,
                )
                break
        guide_replacement_count += 1
        changed = True

    if changed:
        bundle_path.write_text(source, encoding="utf-8")
    return {
        "bundle": str(bundle_path.relative_to(dist)),
        "original_sha256": original_sha,
        "patched_sha256": sha256(bundle_path),
        "calibration_runtime_sync_replacements": replacement_count,
        "calibration_guide_replacements": guide_replacement_count,
    }


def disable_auto_rest_area(dist: Path) -> dict[str, object]:
    index_path = dist / "index.html"
    html = index_path.read_text(encoding="utf-8")
    match = re.search(r'src="/(assets/index-[^"]+\.js)"', html)
    if not match:
        raise SystemExit("main Vite bundle not found in index.html")
    bundle_path = dist / match.group(1)
    source = bundle_path.read_text(encoding="utf-8")
    original_sha = sha256(bundle_path)
    if MANUAL_REST_STAGE in source:
        replacement_count = 0
    else:
        replacement_count = source.count(AUTO_REST_STAGE)
        if replacement_count != 1:
            raise SystemExit(
                "known automatic rest-area stage signature not found; "
                "refusing to patch"
            )
        source = source.replace(AUTO_REST_STAGE, MANUAL_REST_STAGE, 1)
        bundle_path.write_text(source, encoding="utf-8")
    return {
        "bundle": str(bundle_path.relative_to(dist)),
        "original_sha256": original_sha,
        "patched_sha256": sha256(bundle_path),
        "auto_rest_area_replacements": replacement_count,
    }


def patch_alert_popup_lifecycle(dist: Path) -> dict[str, object]:
    index_path = dist / "index.html"
    html = index_path.read_text(encoding="utf-8")
    match = re.search(r'src="/(assets/index-[^"]+\.js)"', html)
    if not match:
        raise SystemExit("main Vite bundle not found in index.html")
    bundle_path = dist / match.group(1)
    source = bundle_path.read_text(encoding="utf-8")
    original_sha = sha256(bundle_path)
    if DISMISS_ALERT_ON_LEVEL_ZERO in source:
        replacement_count = 0
    else:
        replacement_count = source.count(STICKY_ALERT_RESET)
        if replacement_count != 1:
            raise SystemExit(
                "known alert lifecycle signature not found; "
                "refusing to patch"
            )
        source = source.replace(
            STICKY_ALERT_RESET,
            DISMISS_ALERT_ON_LEVEL_ZERO,
            1,
        )
        bundle_path.write_text(source, encoding="utf-8")
    return {
        "bundle": str(bundle_path.relative_to(dist)),
        "original_sha256": original_sha,
        "patched_sha256": sha256(bundle_path),
        "alert_popup_lifecycle_replacements": replacement_count,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("dist", type=Path)
    parser.add_argument("--calibration-only", action="store_true")
    parser.add_argument("--disable-auto-rest-area", action="store_true")
    parser.add_argument("--alert-popup-lifecycle", action="store_true")
    args = parser.parse_args()
    dist = args.dist.resolve()
    if args.calibration_only:
        result = patch_calibration_bundle(dist)
        manifest_path = dist / "ILONA_PATCH_MANIFEST.json"
        manifest = (
            json.loads(manifest_path.read_text(encoding="utf-8"))
            if manifest_path.exists()
            else {}
        )
        manifest["calibration_runtime_sync"] = result
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(json.dumps(result, ensure_ascii=False))
        return
    if args.disable_auto_rest_area:
        result = disable_auto_rest_area(dist)
        manifest_path = dist / "ILONA_PATCH_MANIFEST.json"
        manifest = (
            json.loads(manifest_path.read_text(encoding="utf-8"))
            if manifest_path.exists()
            else {}
        )
        manifest["manual_rest_area_test_only"] = result
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(json.dumps(result, ensure_ascii=False))
        return
    if args.alert_popup_lifecycle:
        result = patch_alert_popup_lifecycle(dist)
        manifest_path = dist / "ILONA_PATCH_MANIFEST.json"
        manifest = (
            json.loads(manifest_path.read_text(encoding="utf-8"))
            if manifest_path.exists()
            else {}
        )
        manifest["alert_popup_lifecycle"] = result
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(json.dumps(result, ensure_ascii=False))
        return
    index_path = dist / "index.html"
    html = index_path.read_text(encoding="utf-8")
    match = re.search(r'src="/(assets/index-[^"]+\.js)"', html)
    if not match:
        raise SystemExit("main Vite bundle not found in index.html")
    bundle_path = dist / match.group(1)
    original_sha = sha256(bundle_path)
    source = bundle_path.read_text(encoding="utf-8")

    backend_match = BACKEND_PATTERN.search(source)
    if not backend_match:
        raise SystemExit("known demo backend signature not found; refusing to patch")
    source, backend_count = BACKEND_PATTERN.subn(
        bridge_source(
            backend_match.group("risk"),
            backend_match.group("backend"),
            backend_match.group("factory"),
        ),
        source,
        count=1,
    )
    modal_replacement = (
        'i=window.__ILONA_REST_AREA__||(window.__ILONA_REST_AREA__='
        '{name:"졸음쉼터 조회 중",facilities:"",distance:"-",eta:"-"});'
        'function o(){n.setNavReturnPath(t.currentRoute.value.fullPath||"/main"),'
        'n.dismissAlert(),t.push("/navigation")}'
    )
    source, modal_count = REST_MODAL_PATTERN.subn(
        modal_replacement,
        source,
        count=1,
    )
    if modal_count != 1:
        raise SystemExit("known rest-area modal signature not found; refusing to patch")
    title_count = source.count('"휴게소 안내"')
    if title_count != 2:
        raise SystemExit("known rest-area title signature not found; refusing to patch")
    source = source.replace('"휴게소 안내"', '"휴식 장소 안내"')
    old_copy = (
        '" 졸음 징후가 감지되었습니다. 안전을 위해 가까운 휴게소에서 '
        '휴식하세요. "'
    )
    new_copy = (
        '" 졸음 징후가 감지되었습니다. 안전을 위해 추천 휴식 장소에서 '
        '휴식하세요. "'
    )
    copy_count = source.count(old_copy)
    if copy_count != 1:
        raise SystemExit("known rest-area copy signature not found; refusing to patch")
    source = source.replace(old_copy, new_copy, 1)
    bundle_path.write_text(source, encoding="utf-8")
    calibration_result = patch_calibration_bundle(dist)
    rest_area_result = disable_auto_rest_area(dist)
    alert_popup_result = patch_alert_popup_lifecycle(dist)
    manifest = {
        "patch": "orin_bridge_and_rest_area_v1",
        "bundle": str(bundle_path.relative_to(dist)),
        "original_sha256": original_sha,
        "patched_sha256": sha256(bundle_path),
        "backend_replacements": backend_count,
        "modal_replacements": modal_count,
        "rest_place_copy_replacements": title_count + copy_count,
        "calibration_runtime_sync": calibration_result,
        "manual_rest_area_test_only": rest_area_result,
        "alert_popup_lifecycle": alert_popup_result,
    }
    (dist / "ILONA_PATCH_MANIFEST.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(manifest, ensure_ascii=False))


if __name__ == "__main__":
    main()
