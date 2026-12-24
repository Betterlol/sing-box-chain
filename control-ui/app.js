const state={token:"",config:null,status:null,dirty:false,operation:false,sourceSeq:0,exitSeq:0};
const $=selector=>document.querySelector(selector);
const esc=value=>String(value??"").replace(/[&<>"']/g,ch=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[ch]));
const notify=(message,kind="")=>{const toast=$("#toast");toast.textContent=message;toast.className=`toast ${kind}`.trim();setTimeout(()=>toast.classList.add("hidden"),4200)};

async function request(path,options={}){
  const headers={...(options.headers||{})};
  if(state.token) headers["X-Control-Token"]=state.token;
  if(options.body) headers["Content-Type"]="application/json";
  const response=await fetch(path,{...options,headers,cache:"no-store",credentials:"same-origin"});
  const data=await response.json().catch(()=>({error:"服务端返回了无法读取的数据。"}));
  if(!response.ok) throw new Error(data.error||`请求失败 (${response.status})`);
  return data;
}

function setDirty(){state.dirty=true;$("#config-message").textContent="有未保存修改";$("#apply-config").disabled=true}
function field(label,value,field,type="text",placeholder="",attrs=""){
  return `<div class="field"><label>${esc(label)}</label><input type="${type}" data-field="${esc(field)}" value="${esc(value)}" placeholder="${esc(placeholder)}" ${attrs}></div>`
}
function check(label,checked,field){return `<label class="inline-check"><input type="checkbox" data-field="${esc(field)}" ${checked?"checked":""}>${esc(label)}</label>`}

function renderSources(){
  const container=$("#sources");
  if(!state.config.sources.length){container.innerHTML='<p class="muted">还没有订阅来源。</p>';return}
  container.innerHTML=state.config.sources.map((source,index)=>`<article class="form-card" data-source-index="${index}">
    <div class="form-card-head"><strong>${esc(source.label||source.id||"新订阅")}</strong><button class="remove-button" type="button" data-remove-source aria-label="删除订阅">×</button></div>
    <div class="form-grid">
      ${field("来源 ID",source.id,"id","text","",source.has_url?'readonly title="已存在的 ID 不可更改"':'')}${field("名称",source.label,"label")}${field("节点前缀",source.prefix,"prefix")}
      ${field("订阅地址", "", "url", "url", source.has_url?"已保存；留空保持不变":"粘贴 HTTPS 订阅地址", 'autocomplete="off"')}
      <div class="field"><span class="field-label">使用状态</span>${check("启用此订阅",source.enabled,"enabled")}</div>
    </div></article>`).join("");
}
function renderExits(){
  const container=$("#exits");
  if(!state.config.exits.length){container.innerHTML='<p class="muted">还没有出口渠道。</p>';return}
  container.innerHTML=state.config.exits.map((channel,index)=>{
    const servers=(channel.servers||[]).map(row=>`${row.server}:${row.port}`).join("\n");
    return `<article class="form-card" data-exit-index="${index}">
      <div class="form-card-head"><strong>${esc(channel.label||channel.id||"新渠道")}</strong><button class="remove-button" type="button" data-remove-exit aria-label="删除出口渠道">×</button></div>
      <div class="form-grid">
        ${field("渠道 ID",channel.id,"id","text","",channel.existing?'readonly title="已存在的 ID 不可更改"':'')}${field("名称",channel.label,"label")}${field("节点前缀",channel.prefix,"prefix")}
        <div class="field"><label>协议</label><select data-field="protocol"><option value="socks5" ${channel.protocol==="socks5"?"selected":""}>SOCKS5</option><option value="http" ${channel.protocol==="http"?"selected":""}>HTTP</option></select></div>
        ${field("入口 detour",channel.detour,"detour","text","默认 front")}${field("默认节点序号",channel.default_index||1,"default_index","number","1",'min="1"')}
        ${field("用户名", "", "username", "password", channel.has_username?"已保存；留空保持不变":"可选用户名", 'autocomplete="new-password"')}
        ${field("密码", "", "password", "password", channel.has_password?"已保存；留空保持不变":"可选密码", 'autocomplete="new-password"')}
        <div class="field"><span class="field-label">凭证管理</span>${check("清除已保存凭证",false,"clear_credentials")}</div>
      </div>
      <div class="field spaced-field"><label>服务器（每行 host:port）</label><textarea data-field="servers" spellcheck="false" placeholder="proxy.example.com:1080">${esc(servers)}</textarea></div>
    </article>`
  }).join("");
}
function renderRoutes(){
  const route=state.config.route;const fields=[
    ["直连名单","direct"],["仅入口名单","front_only"],["仅出口名单","exit_only"]
  ];
  const builtin=`<article class="route-card" style="grid-column:1/-1" data-route="builtin"><div class="route-card-head"><strong>内置直连</strong></div><div class="field">${check("私网 IP 直连",route.private_direct_enabled!==false,"private_direct_enabled")}${check("geosite-cn 国内域名",route.geosite_cn_direct_enabled!==false,"geosite_cn_direct_enabled")}${check("geoip-cn 国内 IP",route.geoip_cn_direct_enabled!==false,"geoip_cn_direct_enabled")}</div></article>`;
  $("#routes").innerHTML=fields.map(([title,key])=>`<article class="route-card" data-route="${key}"><div class="route-card-head"><strong>${title}</strong>${check("启用",route[`${key}_enabled`],`${key}_enabled`)}</div><div class="field"><label>域名后缀，每行一个</label><textarea data-field="${key}_domains" spellcheck="false">${esc((route[`${key}_domains`]||[]).join("\n"))}</textarea></div></article>`).join("")+builtin;
  $("#tun-enabled").checked=state.config.tun.enabled;
  $("#tun-label").textContent=state.config.tun.enabled?"配置启用 TUN":"配置使用非 TUN";
}
function renderConfig(){renderSources();renderExits();renderRoutes();state.dirty=false;$("#apply-config").disabled=false;$("#config-message").textContent="已载入已保存配置；修改需先保存。"}
function renderStatus(){
  const s=state.status;if(!s)return;
  const mode=s.mode==="tun"?"TUN 全局接管":s.mode==="mixed"?"系统代理模式":"未运行";
  $("#core-status").textContent=s.running?mode:"sing-box 未运行";
  $("#core-status").className=`status-chip ${s.running?"online":"offline"}`;
  $("#runtime-mode").textContent=mode;
  $("#runtime-detail").textContent=s.running?`PID ${((s.pids||[]).join(", "))||"—"}`:"启动后入口选择与代理规则生效";
  const proxy=s.proxy||{};
  $("#proxy-state").textContent=proxy.enabled?"已开启":"已关闭";
  $("#proxy-detail").textContent=proxy.server?`${proxy.server}${proxy.enabled&&!proxy.listening?"（端口无监听）":""}`:"未设置代理服务器";
  const groups=s.groups||{};
  $("#selector-state").textContent=`${groups.front?.now||"—"} / ${groups.exit?.now||"—"}`;
  const warning=$("#warning");
  if(s.config_pending){warning.textContent="源配置已保存但尚未应用；请先点击“应用并重启”，再启动或切换模式。";warning.classList.remove("hidden")}
  else if(proxy.enabled&&!proxy.listening){warning.textContent="系统代理已开启，但目标端口没有监听；当前可能无法联网。请启动 sing-box 或关闭系统代理。";warning.classList.remove("hidden")}
  else if(proxy.enabled&&s.mode==="tun"){warning.textContent="当前是 TUN 模式，但系统代理仍开启，可能形成双重代理。";warning.classList.remove("hidden")}
  else{warning.classList.add("hidden")}
  const busy=state.operation;
  $("#proxy-on").disabled=busy||s.mode!=="mixed"||proxy.enabled||!s.listener;
  $("#proxy-off").disabled=busy||!proxy.enabled;
  $("#proxy-restore").disabled=busy||!proxy.has_backup;
  $("#stop-core").disabled=busy||!s.running;
  $("#start-tun").disabled=busy||s.config_pending||!s.generated_tun;
  $("#start-mixed").disabled=busy||s.config_pending;
}
async function refresh(){
  try{const [status,config]=await Promise.all([request("/api/status"),request("/api/config")]);state.status=status;state.config=config;renderStatus();renderConfig()}
  catch(error){$("#core-status").textContent="控制器连接失败";$("#core-status").className="status-chip offline";$("#config-message").textContent=error.message}
}
async function refreshStatus(){
  try{state.status=await request("/api/status");renderStatus()}
  catch(error){$("#core-status").textContent="控制器连接失败";$("#core-status").className="status-chip offline";$("#config-message").textContent=error.message}
}
function collectConfig(){
  const sources=[...document.querySelectorAll("[data-source-index]")].map(card=>({
    id:card.querySelector('[data-field="id"]').value,
    label:card.querySelector('[data-field="label"]').value,
    prefix:card.querySelector('[data-field="prefix"]').value,
    enabled:card.querySelector('[data-field="enabled"]').checked,
    url:card.querySelector('[data-field="url"]').value.trim()
  }));
  const exits=[...document.querySelectorAll("[data-exit-index]")].map(card=>{
    const servers=card.querySelector('[data-field="servers"]').value.split(/\r?\n/).map(line=>line.trim()).filter(Boolean).map(line=>{
      const match=line.match(/^(.+):(\d+)$/);if(!match)throw new Error(`出口节点格式错误：${line}`);
      const host=match[1].replace(/^\[|\]$/g,"");return {server:host,port:Number(match[2])}
    });
    return {id:card.querySelector('[data-field="id"]').value,label:card.querySelector('[data-field="label"]').value,
      prefix:card.querySelector('[data-field="prefix"]').value,protocol:card.querySelector('[data-field="protocol"]').value,
      detour:card.querySelector('[data-field="detour"]').value,default_index:Number(card.querySelector('[data-field="default_index"]').value),
      username:card.querySelector('[data-field="username"]').value,password:card.querySelector('[data-field="password"]').value,
      clear_credentials:card.querySelector('[data-field="clear_credentials"]').checked,servers}
  });
  const route={};
  for(const key of ["direct","front_only","exit_only"]){const card=document.querySelector(`[data-route="${key}"]`);route[`${key}_enabled`]=card.querySelector(`[data-field="${key}_enabled"]`).checked;route[`${key}_domains`]=card.querySelector(`[data-field="${key}_domains"]`).value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean)}
  const builtin=document.querySelector('[data-route="builtin"]');
  for(const key of ["private_direct_enabled","geosite_cn_direct_enabled","geoip_cn_direct_enabled"]) route[key]=builtin.querySelector(`[data-field="${key}"]`).checked;
  return {revision:state.config.revision,sources,exits,route,tun:{enabled:$("#tun-enabled").checked}}
}
async function saveConfig(){
  let payload;try{payload=collectConfig()}catch(error){notify(error.message,"error");return false}
  $("#save-config").disabled=true;
  try{state.config=await request("/api/config",{method:"POST",body:JSON.stringify(payload)});state.dirty=false;renderConfig();notify("配置已保存；代理尚未改变。","success");return true}
  catch(error){notify(error.message,"error");$("#config-message").textContent=error.message;return false}
  finally{$("#save-config").disabled=false}
}
async function runAction(action,title,confirmMessage=""){
  if(state.operation)return;
  if(confirmMessage&&!window.confirm(confirmMessage))return;
  if(state.dirty){notify("请先保存配置，再执行此操作。","error");return}
  state.operation=true;$("#operation-box").classList.remove("hidden");$("#operation-box .spinner").classList.remove("hidden");$("#operation-title").textContent=title;$("#operation-output").textContent="等待本机操作完成…";
  document.querySelectorAll(".action-card .button,#apply-config").forEach(button=>button.disabled=true);
  try{
    const started=await request("/api/operations",{method:"POST",body:JSON.stringify({action})});
    let result;
    do{await new Promise(resolve=>setTimeout(resolve,900));result=await request(`/api/operations/${encodeURIComponent(started.id)}`);$("#operation-title").textContent=result.status==="running"?`${title}（处理中）`:title}
    while(result.status==="queued"||result.status==="running");
    $("#operation-output").textContent=result.output|| (result.status==="succeeded"?"操作完成。":"操作失败，没有更多错误信息。");
    notify(result.status==="succeeded"?"操作完成。":"操作未成功，请查看执行信息。",result.status==="succeeded"?"success":"error");
    await refresh();
  }catch(error){$("#operation-title").textContent="操作失败";$("#operation-output").textContent=error.message;notify(error.message,"error")}
  finally{state.operation=false;$("#operation-box .spinner").classList.add("hidden");$("#apply-config").disabled=state.dirty;renderStatus()}
}

document.addEventListener("input",event=>{if(event.target.closest("#sources,#exits,#routes")||event.target.id==="tun-enabled")setDirty()});
document.addEventListener("change",event=>{if(event.target.closest("#sources,#exits,#routes")||event.target.id==="tun-enabled")setDirty();if(event.target.id==="tun-enabled")$("#tun-label").textContent=event.target.checked?"配置启用 TUN":"配置使用非 TUN"});
document.addEventListener("click",event=>{
  const removeSource=event.target.closest("[data-remove-source]");if(removeSource){removeSource.closest("[data-source-index]").remove();setDirty();return}
  const removeExit=event.target.closest("[data-remove-exit]");if(removeExit){removeExit.closest("[data-exit-index]").remove();setDirty();return}
});
$("#add-source").addEventListener("click",()=>{state.config.sources.push({id:`new${++state.sourceSeq}`,label:"新订阅",prefix:`N${state.sourceSeq}`,enabled:true,has_url:false});renderSources();setDirty()});
$("#add-exit").addEventListener("click",()=>{state.config.exits.push({id:`new${++state.exitSeq}`,label:"新出口",prefix:`X${state.exitSeq}`,protocol:"socks5",detour:"front",default_index:1,has_username:false,has_password:false,servers:[]});renderExits();setDirty()});
$("#refresh").addEventListener("click",refreshStatus);
$("#reload-config").addEventListener("click",()=>{if(state.dirty&&!window.confirm("放弃尚未保存的配置修改并重新载入？"))return;refresh()});
$("#save-config").addEventListener("click",saveConfig);
$("#apply-config").addEventListener("click",()=>runAction("apply","重建配置并重启","应用会重建 sing-box 配置并重启内核，当前连接会中断。确定继续？"));
$("#proxy-on").addEventListener("click",()=>runAction("proxy_on","打开系统代理"));
$("#proxy-off").addEventListener("click",()=>runAction("proxy_off","关闭系统代理"));
$("#proxy-restore").addEventListener("click",()=>runAction("proxy_restore","恢复原系统代理设置","将恢复第一次启用代理前保存的 Windows 设置。确定继续？"));
$("#start-tun").addEventListener("click",()=>runAction("start_tun","启动 TUN 模式"));
$("#start-mixed").addEventListener("click",()=>runAction("start_mixed","启动非 TUN 系统代理模式"));
$("#stop-core").addEventListener("click",()=>runAction("stop","停止 sing-box","停止代理可能会影响当前网络连接。确定继续？"));

(async()=>{try{const session=await request("/api/session");state.token=session.token;await refresh();setInterval(refreshStatus,5000)}catch(error){notify(error.message,"error")}})();
