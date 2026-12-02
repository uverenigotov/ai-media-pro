export default function(component) {
  const {parentElement, data, setTriggerValue} = component;
  const ruler = parentElement.querySelector("#amp-timeline-ruler");
  const lanesRoot = parentElement.querySelector("#amp-timeline-lanes");
  if (!ruler || !lanesRoot) return;
  const items = Array.isArray(data?.items) ? data.items : [];
  const laneNames = ["V1","V2","A1","A2"];
  const maxEnd = Math.max(10, ...items.map(x => Number(x.timeline_start||0)+Number(x.duration||0)));
  const total = Math.ceil((maxEnd + 5) / 5) * 5;
  const pxPerSecond = 72;
  const trackWidth = Math.max(720, total * pxPerSecond);
  const old = parentElement.querySelector(".amp-scroll");
  if (old) old.remove();
  const scroll = document.createElement("div");
  scroll.className = "amp-scroll";
  const inner = document.createElement("div");
  inner.className = "amp-inner";
  inner.style.width = (trackWidth + 52) + "px";
  ruler.style.width = trackWidth + "px";
  ruler.replaceChildren();
  for (let t=0; t<=total; t+=5) {
    const tick=document.createElement("span");
    tick.className="amp-tick";
    tick.style.left=(t*pxPerSecond)+"px";
    tick.textContent=t+"с";
    ruler.appendChild(tick);
  }
  inner.appendChild(ruler);
  lanesRoot.replaceChildren();
  for (const lane of laneNames) {
    const row=document.createElement("div"); row.className="amp-lane"; row.dataset.track=lane;
    const label=document.createElement("div"); label.className="amp-lane-label"; label.textContent=lane;
    const track=document.createElement("div"); track.className="amp-track"; track.style.width=trackWidth+"px";
    row.append(label,track);
    for (const item of items.filter(x=>x.track===lane)) {
      const clip=document.createElement("div");
      clip.className="amp-clip "+lane.toLowerCase();
      clip.dataset.id=item.id;
      clip.style.left=(Math.max(0,Number(item.timeline_start||0))*pxPerSecond)+"px";
      clip.style.width=Math.max(26,Number(item.duration||1)*pxPerSecond)+"px";
      clip.textContent=item.name || "Фрагмент";
      clip.title=(item.name||"Фрагмент")+" · "+Number(item.timeline_start||0).toFixed(2)+" сек.";
      clip.addEventListener("pointerdown", event=>{
        if(event.button!==0) return;
        event.preventDefault();
        const startX=event.clientX;
        const initialLeft=parseFloat(clip.style.left)||0;
        clip.classList.add("dragging");
        clip.setPointerCapture(event.pointerId);
        const originalTrack = item.track;
        const videoTracks = ["V1","V2"];
        const audioTracks = ["A1","A2"];
        const allowedTracks = videoTracks.includes(originalTrack) ? videoTracks : audioTracks;
        let targetTrack = originalTrack;
        const move=e=>{
          const next=Math.min(trackWidth-clip.offsetWidth,Math.max(0,initialLeft+(e.clientX-startX)));
          clip.style.left=next+"px";
          const underPointer=document.elementFromPoint(e.clientX,e.clientY);
          const lane=underPointer?.closest(".amp-lane");
          const candidate=lane?.dataset.track;
          if(candidate && allowedTracks.includes(candidate)) {
            targetTrack=candidate;
            lanesRoot.querySelectorAll(".amp-lane").forEach(row=>row.classList.toggle("drop-target",row.dataset.track===targetTrack));
          }
        };
        const finish=e=>{
          clip.classList.remove("dragging");
          lanesRoot.querySelectorAll(".amp-lane").forEach(row=>row.classList.remove("drop-target"));
          clip.removeEventListener("pointermove",move);
          clip.removeEventListener("pointerup",finish);
          clip.removeEventListener("pointercancel",finish);
          const seconds=Math.round((Math.max(0,parseFloat(clip.style.left)||0)/pxPerSecond)*100)/100;
          const positions=items.map(x=>({
            id:x.id,
            timeline_start:x.id===item.id?seconds:Number(x.timeline_start||0),
            track:x.id===item.id?targetTrack:x.track
          }));
          setTriggerValue("moved",positions);
        };
        clip.addEventListener("pointermove",move);
        clip.addEventListener("pointerup",finish);
        clip.addEventListener("pointercancel",finish);
      });
      track.appendChild(clip);
    }
    inner.appendChild(row);
  }
  scroll.appendChild(inner);
  lanesRoot.appendChild(scroll);
}