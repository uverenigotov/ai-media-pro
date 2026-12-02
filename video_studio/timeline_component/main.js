export default function(component) {
  const {parentElement, data, setTriggerValue} = component;
  const ruler = parentElement.querySelector("#amp-timeline-ruler");
  const lanesRoot = parentElement.querySelector("#amp-timeline-lanes");
  if (!ruler || !lanesRoot) return;
  const items = Array.isArray(data?.items) ? data.items : [];
  const laneNames = ["V1","V2","A1","A2"];
  const videoLanes = ["V1","V2"];
  const totalEnd = Math.max(10, ...items.map(x => Number(x.timeline_start||0)+Number(x.duration||0)));
  const total = Math.ceil((totalEnd + 5) / 5) * 5;
  const pxPerSecond = 72;
  const trackWidth = Math.max(720, total * pxPerSecond);

  const nearestVideoSlot = (movingId, lane, desiredStart, duration) => {
    const occupied = items
      .filter(x => x.id !== movingId && x.track === lane)
      .map(x => ({
        start: Math.max(0, Number(x.timeline_start || 0)),
        end: Math.max(0, Number(x.timeline_start || 0)) + Math.max(0.1, Number(x.duration || 0.1))
      }))
      .sort((a,b) => a.start - b.start);
    const maxStart = Math.max(0, total - duration);
    const slots = [];
    let cursor = 0;
    for (const clip of occupied) {
      const high = Math.min(maxStart, clip.start - duration);
      if (high >= cursor) slots.push([cursor, high]);
      cursor = Math.max(cursor, clip.end);
    }
    if (maxStart >= cursor) slots.push([cursor, maxStart]);
    if (!slots.length) return null;
    let best = null;
    for (const [low, high] of slots) {
      const value = Math.max(low, Math.min(high, desiredStart));
      if (best === null || Math.abs(value - desiredStart) < Math.abs(best - desiredStart)) best = value;
    }
    return best;
  };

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
    const row=document.createElement("div");
    row.className="amp-lane";
    row.dataset.track=lane;
    const label=document.createElement("div");
    label.className="amp-lane-label";
    label.textContent=lane;
    const track=document.createElement("div");
    track.className="amp-track";
    track.style.width=trackWidth+"px";
    row.append(label,track);

    for (const item of items.filter(x=>x.track===lane)) {
      const clip=document.createElement("div");
      clip.className="amp-clip "+lane.toLowerCase();
      clip.dataset.id=item.id;
      clip.style.left=(Math.max(0,Number(item.timeline_start||0))*pxPerSecond)+"px";
      clip.style.width=Math.max(26,Number(item.duration||1)*pxPerSecond)+"px";
      
      const clipLabel=document.createElement("span");
      clipLabel.className="amp-clip-label";
      clipLabel.textContent=item.name || "Фрагмент";
      const leftHandle=document.createElement("span");
      leftHandle.className="amp-trim-handle amp-trim-left";
      leftHandle.title="Обрезать начало";
      const rightHandle=document.createElement("span");
      rightHandle.className="amp-trim-handle amp-trim-right";
      rightHandle.title="Обрезать конец";
      clip.append(leftHandle,clipLabel,rightHandle);
      clip.title=(item.name||"Фрагмент")+" · "+Number(item.timeline_start||0).toFixed(2)+" сек.";

      clip.addEventListener("pointerdown", event=>{
        if(event.target.closest(".amp-trim-handle")) return;
        if(event.button!==0) return;
        event.preventDefault();
        const startX=event.clientX;
        const startY=event.clientY;
        const initialLeft=parseFloat(clip.style.left)||0;
        const originalTrack=item.track;
        const isVideo=videoLanes.includes(originalTrack);
        const allowedTracks=isVideo?videoLanes:["A1","A2"];
        const duration=Math.max(0.1,Number(item.duration||0.1));
        const laneRows=Array.from(lanesRoot.querySelectorAll(".amp-lane"));
        const originalRowIndex=laneNames.indexOf(originalTrack);
        let targetTrack=originalTrack;
        let finalLeft=initialLeft;
        let movedVertically=false;

        const getTargetLane = (clientY) => {
          const row = laneRows.find(candidate => {
            const rect=candidate.getBoundingClientRect();
            return clientY>=rect.top && clientY<=rect.bottom;
          });
          const candidate=row?.dataset.track;
          return candidate && allowedTracks.includes(candidate) ? candidate : null;
        };

        clip.classList.add("dragging");
        clip.setPointerCapture(event.pointerId);

        const move=e=>{
          const desired=Math.max(0,(initialLeft+(e.clientX-startX))/pxPerSecond);
          const candidate=getTargetLane(e.clientY);
          if(candidate) targetTrack=candidate;

          let seconds;
          if(isVideo){
            seconds=nearestVideoSlot(item.id,targetTrack,desired,duration);
            if(seconds===null){
              targetTrack=originalTrack;
              seconds=nearestVideoSlot(item.id,originalTrack,desired,duration);
            }
          } else {
            seconds=Math.min(Math.max(0,total-duration),desired);
          }
          if(seconds===null) seconds=Number(item.timeline_start||0);
          finalLeft=seconds*pxPerSecond;
          clip.style.left=finalLeft+"px";

          const targetIndex=laneNames.indexOf(targetTrack);
          const rowDelta=targetIndex-originalRowIndex;
          movedVertically=rowDelta!==0;
          clip.style.transform=movedVertically?("translateY("+(rowDelta*52)+"px)"):"";
          lanesRoot.querySelectorAll(".amp-lane").forEach(row=>
            row.classList.toggle("drop-target",row.dataset.track===targetTrack)
          );
        };

        const finish=()=>{
          clip.classList.remove("dragging");
          clip.style.transform="";
          lanesRoot.querySelectorAll(".amp-lane").forEach(row=>row.classList.remove("drop-target"));
          clip.removeEventListener("pointermove",move);
          clip.removeEventListener("pointerup",finish);
          clip.removeEventListener("pointercancel",finish);
          const seconds=Math.round((Math.max(0,finalLeft)/pxPerSecond)*100)/100;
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

      for (const handle of (videoLanes.includes(lane) ? [leftHandle,rightHandle] : [])) {
        handle.addEventListener("pointerdown", event => {
          if(event.button!==0) return;
          event.preventDefault();
          event.stopPropagation();
          const edge=handle.classList.contains("amp-trim-left")?"left":"right";
          const startX=event.clientX;
          const initialStart=Number(item.source_start ?? 0);
          const initialEnd=Number(item.source_end ?? item.duration ?? 1);
          const sourceDuration=Math.max(initialEnd,Number(item.source_duration ?? initialEnd));
          const minDuration=0.2;
          let nextStart=initialStart;
          let nextEnd=initialEnd;
          let nextTimeline=Number(item.timeline_start||0);
          handle.setPointerCapture(event.pointerId);
          clip.classList.add("trimming");
          const move=e=>{
            const delta=(e.clientX-startX)/pxPerSecond;
            if(edge==="left"){
              nextStart=Math.max(0,Math.min(initialEnd-minDuration,initialStart+delta));
              nextTimeline=Math.max(0,Number(item.timeline_start||0)+(nextStart-initialStart));
              clip.style.left=(nextTimeline*pxPerSecond)+"px";
              clip.style.width=Math.max(minDuration*pxPerSecond,(initialEnd-nextStart)*pxPerSecond)+"px";
            } else {
              nextEnd=Math.max(initialStart+minDuration,Math.min(sourceDuration,initialEnd+delta));
              clip.style.width=Math.max(minDuration*pxPerSecond,(nextEnd-initialStart)*pxPerSecond)+"px";
            }
          };
          const finish=()=>{
            clip.classList.remove("trimming");
            handle.removeEventListener("pointermove",move);
            handle.removeEventListener("pointerup",finish);
            handle.removeEventListener("pointercancel",finish);
            setTriggerValue("trimmed",[{
              id:item.id,start:Math.round(nextStart*100)/100,
              end:Math.round(nextEnd*100)/100,
              timeline_start:Math.round(nextTimeline*100)/100
            }]);
          };
          handle.addEventListener("pointermove",move);
          handle.addEventListener("pointerup",finish);
          handle.addEventListener("pointercancel",finish);
        });
      }
      track.appendChild(clip);
    }
    inner.appendChild(row);
  }
  scroll.appendChild(inner);
  lanesRoot.appendChild(scroll);
}
