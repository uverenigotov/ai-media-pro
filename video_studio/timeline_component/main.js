export default function(component) {
  const {parentElement, data, setTriggerValue} = component;
  // Components V2 may mount into a ShadowRoot. Use its host for focus,
  // pointer capture and bubbled keyboard/pointer events.
  const eventRoot = parentElement?.host && typeof parentElement.host.addEventListener === "function"
    ? parentElement.host : parentElement;
  const focusComponent = () => {
    if (typeof eventRoot?.focus === "function") eventRoot.focus({preventScroll:true});
  };
  const ruler = parentElement.querySelector("#amp-timeline-ruler");
  const lanesRoot = parentElement.querySelector("#amp-timeline-lanes");
  if (!ruler || !lanesRoot) return;
  if (eventRoot && typeof eventRoot === "object") eventRoot.tabIndex = 0;
  const items = Array.isArray(data?.items) ? data.items : [];
  const laneNames = ["V1","V2","A1","A2"];
  const videoLanes = ["V1","V2"];
  const totalEnd = Math.max(10, ...items.map(x => Number(x.timeline_start||0)+Number(x.duration||0)+(x.extendable?300:0)));
  const total = Math.ceil((totalEnd + 5) / 5) * 5;
  const pxPerSecond = 72;
  const trackWidth = Math.max(720, total * pxPerSecond);
  let playhead = Math.max(0, Math.min(total, Number(data?.playhead || 0)));
  let selectedId = data?.selected_id || null;

  // Preserve the horizontal viewport when Streamlit reruns this component.
  // The DOM may be recreated after every toolbar click, so keep a session-scoped
  // fallback in the browser as well as reading the previous element when present.
  const old = parentElement.querySelector(".amp-scroll");
  let savedScrollLeft = 0;
  try {
    savedScrollLeft = Number(window.sessionStorage.getItem("amp_video_studio_timeline_scroll") || 0);
  } catch (_) {}
  if (old) {
    if (old.scrollLeft > 0) savedScrollLeft = old.scrollLeft;
    old.remove();
  }
  const oldTools = parentElement.querySelector(".amp-tools");
  if (oldTools) oldTools.remove();
  const oldMenu = parentElement.querySelector(".amp-context-menu");
  if (oldMenu) oldMenu.remove();

  const tools = document.createElement("div");
  tools.className = "amp-tools";
  const splitButton = document.createElement("button");
  splitButton.type = "button";
  splitButton.className = "amp-tool-button";
  splitButton.textContent = "✂ Разрезать в позиции курсора (S)";
  splitButton.disabled = !selectedId;
  splitButton.addEventListener("click", () => {
    if (selectedId && playhead > 0) setTriggerValue("split", {id:selectedId,time:playhead});
  });
  const copyButton = document.createElement("button");
  copyButton.type = "button"; copyButton.className = "amp-tool-button";
  copyButton.textContent = "Копировать"; copyButton.disabled = !selectedId;
  copyButton.addEventListener("click", () => { if(selectedId) setTriggerValue("copied", selectedId); });
  const pasteButton = document.createElement("button");
  pasteButton.type = "button"; pasteButton.className = "amp-tool-button";
  pasteButton.textContent = "Вставить"; pasteButton.disabled = !data?.clipboard_id;
  pasteButton.addEventListener("click", () => {
    if(data?.clipboard_id) setTriggerValue("pasted", {source_id:data.clipboard_id,timeline_start:playhead});
  });
  const duplicateButton = document.createElement("button");
  duplicateButton.type = "button"; duplicateButton.className = "amp-tool-button";
  duplicateButton.textContent = "Дублировать"; duplicateButton.disabled = !selectedId;
  duplicateButton.addEventListener("click", () => { if(selectedId) setTriggerValue("duplicated", selectedId); });
  const playheadLabel = document.createElement("span");
  playheadLabel.className = "amp-playhead-label";
  const updatePlayheadLabel = () => { playheadLabel.textContent = "Курсор: " + playhead.toFixed(2) + " сек."; };
  updatePlayheadLabel();
  tools.append(splitButton, copyButton, pasteButton, duplicateButton, playheadLabel);
  ruler.parentElement.insertBefore(tools, ruler);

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

  const marker=document.createElement("div");
  marker.className="amp-playhead";
  marker.style.left=(42+playhead*pxPerSecond)+"px";
  inner.appendChild(marker);
  const setPlayhead = value => {
    playhead=Math.max(0,Math.min(total,Number(value)||0));
    marker.style.left=(42+playhead*pxPerSecond)+"px";
    updatePlayheadLabel();
    setTriggerValue("playhead", playhead);
  };
  ruler.title="Нажми на линейку, чтобы поставить курсор монтажа";
  ruler.addEventListener("click", event => {
    focusComponent();
    const rect=ruler.getBoundingClientRect();
    setPlayhead((event.clientX-rect.left)/pxPerSecond);
  });

  const nearestVideoSlot = (movingId, lane, desiredStart, duration) => {
    const occupied = items.filter(x => x.id !== movingId && x.track === lane)
      .map(x => ({start:Math.max(0,Number(x.timeline_start||0)),
        end:Math.max(0,Number(x.timeline_start||0))+Math.max(0.1,Number(x.duration||0.1))}))
      .sort((a,b)=>a.start-b.start);
    const maxStart=Math.max(0,total-duration), slots=[];
    let cursor=0;
    for(const clip of occupied){
      const high=Math.min(maxStart,clip.start-duration);
      if(high>=cursor) slots.push([cursor,high]);
      cursor=Math.max(cursor,clip.end);
    }
    if(maxStart>=cursor) slots.push([cursor,maxStart]);
    if(!slots.length) return null;
    let best=null;
    for(const [low,high] of slots){
      const value=Math.max(low,Math.min(high,desiredStart));
      if(best===null||Math.abs(value-desiredStart)<Math.abs(best-desiredStart)) best=value;
    }
    return best;
  };

  const showContextMenu = (item, event) => {
    const previous=parentElement.querySelector(".amp-context-menu");
    if(previous) previous.remove();
    selectedId=item.id;
    lanesRoot.querySelectorAll(".amp-clip").forEach(el=>el.classList.toggle("selected",el.dataset.id===selectedId));
    splitButton.disabled=false; copyButton.disabled=false; duplicateButton.disabled=false;
    const menu=document.createElement("div");
    menu.className="amp-context-menu";
    const split=document.createElement("button");
    split.type="button"; split.textContent="✂ Разрезать в позиции курсора";
    split.disabled=!(playhead>Number(item.timeline_start||0)+0.01 &&
      playhead<Number(item.timeline_start||0)+Number(item.duration||0)-0.01);
    split.addEventListener("click",()=>{
      menu.remove();
      if(!split.disabled) setTriggerValue("split",{id:item.id,time:playhead});
    });
    const del=document.createElement("button");
    del.type="button"; del.className="amp-delete-action"; del.textContent="Удалить";
    del.addEventListener("click",()=>{menu.remove();setTriggerValue("deleted",item.id);});
    const copy=document.createElement("button");
    copy.type="button"; copy.textContent="Копировать";
    copy.addEventListener("click",()=>{
      menu.remove();
      setTriggerValue("selected",item.id);
      setTriggerValue("copied",item.id);
    });
    const duplicate=document.createElement("button");
    duplicate.type="button"; duplicate.textContent="Дублировать";
    duplicate.addEventListener("click",()=>{menu.remove();setTriggerValue("duplicated",item.id);});
    menu.append(split,copy,duplicate,del);
    parentElement.appendChild(menu);
    menu.style.left=Math.max(8,Math.min(event.clientX,window.innerWidth-230))+"px";
    menu.style.top=Math.max(8,Math.min(event.clientY,window.innerHeight-110))+"px";
    const close=e=>{if(!menu.contains(e.target)){menu.remove();eventRoot.removeEventListener("pointerdown",close,true);}};
    setTimeout(()=>eventRoot.addEventListener("pointerdown",close,true),0);
  };

  for (const lane of laneNames) {
    const row=document.createElement("div");
    row.className="amp-lane"; row.dataset.track=lane;
    const label=document.createElement("div");
    label.className="amp-lane-label"; label.textContent=lane;
    const track=document.createElement("div");
    track.className="amp-track"; track.style.width=trackWidth+"px";
    row.append(label,track);

    for(const item of items.filter(x=>x.track===lane)){
      const clip=document.createElement("div");
      clip.className="amp-clip "+lane.toLowerCase();
      clip.dataset.id=item.id;
      if(item.id===selectedId) clip.classList.add("selected");
      clip.style.left=(Math.max(0,Number(item.timeline_start||0))*pxPerSecond)+"px";
      clip.style.width=Math.max(26,Number(item.duration||1)*pxPerSecond)+"px";
      const clipLabel=document.createElement("span");
      clipLabel.className="amp-clip-label"; clipLabel.textContent=item.name||"Фрагмент";
      const leftHandle=document.createElement("span");
      leftHandle.className="amp-trim-handle amp-trim-left"; leftHandle.title="Потяни, чтобы обрезать начало";
      const rightHandle=document.createElement("span");
      rightHandle.className="amp-trim-handle amp-trim-right"; rightHandle.title="Потяни, чтобы обрезать конец";
      clip.append(leftHandle,clipLabel,rightHandle);
      clip.title=(item.name||"Фрагмент")+" · "+Number(item.timeline_start||0).toFixed(2)+" сек. · ПКМ — действия";
      clip.addEventListener("contextmenu",event=>{event.preventDefault();focusComponent();showContextMenu(item,event);});
      clip.addEventListener("pointerdown",event=>{
        if(event.button!==0||event.target.closest(".amp-trim-handle")) return;
        event.preventDefault();
        selectedId=item.id;
        lanesRoot.querySelectorAll(".amp-clip").forEach(el=>el.classList.toggle("selected",el.dataset.id===selectedId));
        splitButton.disabled=false; copyButton.disabled=false; duplicateButton.disabled=false;
        focusComponent();
        const startX=event.clientX,startY=event.clientY,initialLeft=parseFloat(clip.style.left)||0;
        let didMove=false;
        const originalTrack=item.track,isVideo=videoLanes.includes(originalTrack);
        const allowedTracks=isVideo?videoLanes:["A1","A2"];
        const duration=Math.max(0.1,Number(item.duration||0.1));
        const laneRows=Array.from(lanesRoot.querySelectorAll(".amp-lane"));
        const originalRowIndex=laneNames.indexOf(originalTrack);
        let targetTrack=originalTrack,finalLeft=initialLeft;
        const getTargetLane=clientY=>{
          const row=laneRows.find(candidate=>{const rect=candidate.getBoundingClientRect();return clientY>=rect.top&&clientY<=rect.bottom;});
          const candidate=row?.dataset.track;
          return candidate&&allowedTracks.includes(candidate)?candidate:null;
        };
        clip.classList.add("dragging");
        // Capture the pointer on the component root so dragging keeps working
        // even when the pointer leaves the clip or crosses into another lane.
        try { eventRoot.setPointerCapture(event.pointerId); } catch (_) {}
        const move=e=>{
          if(Math.abs(e.clientX-startX)>3 || Math.abs(e.clientY-startY)>3) didMove=true;
          const desired=Math.max(0,(initialLeft+(e.clientX-startX))/pxPerSecond);
          const candidate=getTargetLane(e.clientY); if(candidate) targetTrack=candidate;
          let seconds;
          if(isVideo){
            seconds=nearestVideoSlot(item.id,targetTrack,desired,duration);
            if(seconds===null){targetTrack=originalTrack;seconds=nearestVideoSlot(item.id,originalTrack,desired,duration);}
          } else seconds=Math.min(Math.max(0,total-duration),desired);
          if(seconds===null) seconds=Number(item.timeline_start||0);
          finalLeft=seconds*pxPerSecond; clip.style.left=finalLeft+"px";
          const rowDelta=laneNames.indexOf(targetTrack)-originalRowIndex;
          clip.style.transform=rowDelta!==0?"translateY("+(rowDelta*52)+"px)":"";
          lanesRoot.querySelectorAll(".amp-lane").forEach(r=>r.classList.toggle("drop-target",r.dataset.track===targetTrack));
        };
        const finish=()=>{
          clip.classList.remove("dragging");clip.style.transform="";
          lanesRoot.querySelectorAll(".amp-lane").forEach(r=>r.classList.remove("drop-target"));
          eventRoot.removeEventListener("pointermove",move);
          eventRoot.removeEventListener("pointerup",finish);
          eventRoot.removeEventListener("pointercancel",finish);
          if(didMove){
            const seconds=Math.round((Math.max(0,finalLeft)/pxPerSecond)*100)/100;
            setTriggerValue("moved",items.map(x=>({id:x.id,timeline_start:x.id===item.id?seconds:Number(x.timeline_start||0),track:x.id===item.id?targetTrack:x.track})));
          } else setTriggerValue("selected",item.id);
        };
        eventRoot.addEventListener("pointermove",move);
        eventRoot.addEventListener("pointerup",finish);
        eventRoot.addEventListener("pointercancel",finish);
      });

      for(const handle of [leftHandle,rightHandle]){
        handle.addEventListener("pointerdown",event=>{
          if(event.button!==0)return;
          event.preventDefault();event.stopPropagation();
          focusComponent();
          selectedId=item.id;splitButton.disabled=false;copyButton.disabled=false;duplicateButton.disabled=false;
          lanesRoot.querySelectorAll(".amp-clip").forEach(el=>el.classList.toggle("selected",el.dataset.id===selectedId));
          const edge=handle.classList.contains("amp-trim-left")?"left":"right";
          const startX=event.clientX,initialStart=Number(item.source_start??0);
          const initialEnd=Number(item.source_end??item.duration??1);
          const sourceDuration=Math.max(initialEnd,Number(item.source_duration??initialEnd));
          const minDuration=0.2;
          let nextStart=initialStart,nextEnd=initialEnd,nextTimeline=Number(item.timeline_start||0);
          handle.setPointerCapture(event.pointerId);clip.classList.add("trimming");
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
            handle.removeEventListener("pointermove",move);handle.removeEventListener("pointerup",finish);handle.removeEventListener("pointercancel",finish);
            setTriggerValue("trimmed",[{id:item.id,start:Math.round(nextStart*100)/100,end:Math.round(nextEnd*100)/100,timeline_start:Math.round(nextTimeline*100)/100}]);
          };
          handle.addEventListener("pointermove",move);handle.addEventListener("pointerup",finish);handle.addEventListener("pointercancel",finish);
        });
      }
      track.appendChild(clip);
    }
    inner.appendChild(row);
  }
  scroll.appendChild(inner);lanesRoot.appendChild(scroll);
  scroll.scrollLeft = Math.max(0, savedScrollLeft);
  scroll.addEventListener("scroll", () => {
    try {
      window.sessionStorage.setItem("amp_video_studio_timeline_scroll", String(scroll.scrollLeft));
    } catch (_) {}
  }, {passive:true});
  const keyboardHandler=event=>{
    const typing=["INPUT","TEXTAREA"].includes(event.target?.tagName) ||
      ["INPUT","TEXTAREA"].includes(document.activeElement?.tagName);
    if(!typing && (event.ctrlKey||event.metaKey) && event.key.toLowerCase()==="c" && selectedId){
      event.preventDefault();setTriggerValue("copied",selectedId);
    } else if(!typing && (event.ctrlKey||event.metaKey) && event.key.toLowerCase()==="v" && data?.clipboard_id){
      event.preventDefault();setTriggerValue("pasted",{source_id:data.clipboard_id,timeline_start:playhead});
    } else if(!typing && (event.ctrlKey||event.metaKey) && event.key.toLowerCase()==="d" && selectedId){
      event.preventDefault();setTriggerValue("duplicated",selectedId);
    } else if(!typing && event.key.toLowerCase()==="s" && selectedId){
      event.preventDefault();setTriggerValue("split",{id:selectedId,time:playhead});
    } else if(!typing && (event.key==="Delete" || event.key==="Backspace") && selectedId){
      event.preventDefault();setTriggerValue("deleted",selectedId);
    }
    if(event.key==="Escape"){const menu=parentElement.querySelector(".amp-context-menu");if(menu)menu.remove();}
  };
  eventRoot.addEventListener("keydown",keyboardHandler);
}
