async function refresh(){
  const s=await window.kdDesktop.getAgentStatus();
  const labels={not_started:'Not started',starting:'Starting',running:'Running',paused:'Paused',offline:'Offline — reconnecting',stale:'No recent agent heartbeat',reauth_required:'Re-authentication required',stopped:'Stopped'};
  document.getElementById('state').textContent=labels[s.state]||s.state||'Unknown';
  document.getElementById('connection').textContent=`Backend: ${s.connection||'unknown'}`;
  document.getElementById('risk').textContent=s.risk_level||'Not scored yet';
  document.getElementById('windows').textContent=String(s.windows??0);
  document.getElementById('session').textContent=s.session_id??'—';
  document.getElementById('mode').textContent=s.mode||'—';
}
document.getElementById('refresh').addEventListener('click',refresh);
document.getElementById('open').addEventListener('click',async()=>{await window.kdDesktop.openAgent();setTimeout(refresh,500)});
refresh();setInterval(refresh,2000);
