import type { D1Database } from "./environment.ts";

export async function recordOperationalEvent(
  db: D1Database,
  userId: string | null,
  provider: "worker" | "anthropic" | "elevenlabs" | "assemblyai",
  eventType: "request_failed" | "unhandled_error",
  statusCode: number,
  nowSeconds: number
): Promise<void> {
  try {
    await db.prepare(
      `INSERT INTO operational_events (id, user_id, provider, event_type, status_code, created_at)
       VALUES (?1, ?2, ?3, ?4, ?5, ?6)`
    ).bind(crypto.randomUUID(), userId, provider, eventType, statusCode, nowSeconds).run();
  } catch {
    // Monitoring must never turn an upstream failure into a second user-facing failure.
  }
}

export async function areClaudeRequestsPaused(db: D1Database): Promise<boolean> {
  const setting = await db.prepare("SELECT setting_value FROM system_settings WHERE setting_key = 'claude_requests_paused'")
    .first<{ setting_value: string }>();
  return setting?.setting_value === "true";
}

export async function setClaudeRequestsPaused(db: D1Database, adminUserId: string, paused: boolean, nowSeconds: number): Promise<void> {
  await db.prepare(
    `INSERT INTO system_settings (setting_key, setting_value, updated_by, updated_at)
     VALUES ('claude_requests_paused', ?1, ?2, ?3)
     ON CONFLICT(setting_key) DO UPDATE SET setting_value = excluded.setting_value,
       updated_by = excluded.updated_by, updated_at = excluded.updated_at`
  ).bind(paused ? "true" : "false", adminUserId, nowSeconds).run();
}

export function isAdminEmail(email: string, allowlist?: string): boolean {
  if (!allowlist?.trim()) return false;
  const normalized = email.trim().toLowerCase();
  return allowlist.split(",").some((entry) => entry.trim().toLowerCase() === normalized);
}

export async function recordAdminAction(
  db: D1Database,
  adminUserId: string,
  action: string,
  nowSeconds: number,
  targetUserId: string | null = null
): Promise<void> {
  await db.prepare(
    "INSERT INTO admin_audit_events (id, admin_user_id, action, target_user_id, created_at) VALUES (?1, ?2, ?3, ?4, ?5)"
  ).bind(crypto.randomUUID(), adminUserId, action, targetUserId, nowSeconds).run();
}

export async function getAdminOverview(db: D1Database, nowSeconds: number) {
  const users = await db.prepare(
    `SELECT COUNT(*) AS total_users,
      SUM(CASE WHEN plan = 'pro' THEN 1 ELSE 0 END) AS pro_users,
      SUM(CASE WHEN plan = 'free' THEN 1 ELSE 0 END) AS free_users,
      SUM(CASE WHEN stripe_subscription_status = 'past_due' THEN 1 ELSE 0 END) AS past_due,
      SUM(CASE WHEN cancel_at_period_end = 1 THEN 1 ELSE 0 END) AS canceling
     FROM users`
  ).first<Record<string, number>>();
  const usage = await db.prepare(
    `SELECT r.credit_type, SUM(-r.amount_delta) AS credits_consumed
     FROM credit_ledger r WHERE r.event_type = 'reserve' AND r.created_at >= ?1
       AND EXISTS (SELECT 1 FROM credit_ledger c WHERE c.request_id = r.request_id
         AND c.credit_type = r.credit_type AND c.event_type = 'commit')
     GROUP BY r.credit_type`
  ).all<{ credit_type: string; credits_consumed: number }>();
  const webhook = await db.prepare(
    `SELECT COUNT(*) AS failed_webhooks FROM stripe_webhook_events WHERE processing_status = 'failed'`
  ).first<{ failed_webhooks: number }>();
  const lastActivity = await db.prepare(
    `SELECT created_at, action FROM admin_audit_events ORDER BY created_at DESC LIMIT 1`
  ).first<{ created_at: number; action: string }>();
  const operational = await db.prepare(
    `SELECT COUNT(*) AS failures_24h FROM operational_events WHERE created_at >= ?1`
  ).bind(nowSeconds - 86_400).first<{ failures_24h: number }>();
  const providerSpend = await db.prepare(
    `SELECT SUM(cost_micros) AS cost_micros FROM provider_usage_events WHERE created_at >= ?1`
  ).bind(utcMonthStart(nowSeconds)).first<{ cost_micros: number | null }>();
  const unreportedAssemblyAI = await db.prepare(
    `SELECT COUNT(*) AS count FROM provider_usage_sessions WHERE reported_at IS NULL AND issued_at >= ?1`
  ).bind(utcMonthStart(nowSeconds)).first<{ count: number }>();
  const requestsPaused = await areClaudeRequestsPaused(db);
  return {
    users: users ?? {},
    estimated_mrr_usd: (users?.pro_users ?? 0) * 19,
    provider_cost_this_month_usd: (providerSpend?.cost_micros ?? 0) / 1_000_000,
    unreported_assemblyai_sessions: unreportedAssemblyAI?.count ?? 0,
    credits_last_30_days: Object.fromEntries(usage.results.map((row) => [row.credit_type, row.credits_consumed])),
    failed_webhooks: webhook?.failed_webhooks ?? 0,
    operational_failures_24h: operational?.failures_24h ?? 0,
    claude_requests_paused: requestsPaused,
    last_admin_activity: lastActivity ?? null,
    generated_at: nowSeconds,
  };
}

export async function searchAdminUsers(db: D1Database, query: string, limit = 50) {
  const needle = `%${query.trim().slice(0, 100)}%`;
  const result = await db.prepare(
    `SELECT id, email, plan, created_at, stripe_subscription_status, billing_period_start,
      billing_period_end, cancel_at_period_end, stripe_customer_id
     FROM users WHERE email LIKE ?1 OR id LIKE ?1 ORDER BY created_at DESC LIMIT ?2`
  ).bind(needle, Math.max(1, Math.min(limit, 100))).all();
  return result.results;
}

export async function getAdminUserDetails(db: D1Database, userId: string, nowSeconds: number, providerBudgetLimitMicros = 10_000_000) {
  const user = await db.prepare(
    `SELECT id, email, plan, created_at, stripe_subscription_status, billing_period_start,
      billing_period_end, cancel_at_period_end, stripe_customer_id, stripe_subscription_id, stripe_price_id
     FROM users WHERE id = ?1`
  ).bind(userId).first();
  if (!user) return null;
  const balances = await db.prepare(
    `SELECT credit_type, period_key, SUM(amount_delta) AS balance
     FROM credit_ledger WHERE user_id = ?1 GROUP BY credit_type, period_key ORDER BY period_key DESC`
  ).bind(userId).all();
  const activity = await db.prepare(
    `SELECT credit_type, event_type, amount_delta, request_kind, period_key, created_at
     FROM credit_ledger WHERE user_id = ?1 ORDER BY created_at DESC LIMIT 100`
  ).bind(userId).all();
  const tasks = await db.prepare(
    `SELECT id, task_kind, status, steps_used, maximum_steps, created_at, updated_at, finished_at
     FROM paid_tasks WHERE user_id = ?1 ORDER BY created_at DESC LIMIT 50`
  ).bind(userId).all();
  const cycleStart = Number((user as { plan?: string; billing_period_start?: number | null }).plan === "pro"
    ? (user as { billing_period_start?: number | null }).billing_period_start ?? utcMonthStart(nowSeconds)
    : utcMonthStart(nowSeconds));
  const providerUsage = await db.prepare(
    `SELECT provider, COUNT(*) AS requests, SUM(cost_micros) AS cost_micros,
       SUM(CASE WHEN usage_status = 'partial' THEN 1 ELSE 0 END) AS partial_events
     FROM provider_usage_events WHERE user_id = ?1 AND created_at >= ?2 GROUP BY provider`
  ).bind(userId, cycleStart).all();
  const providerCostMicros = providerUsage.results.reduce((total: number, row: any) => total + Number(row.cost_micros ?? 0), 0);
  const providerBudget = await db.prepare(
    `SELECT COALESCE(SUM(CASE WHEN status = 'settled' THEN actual_cost_micros ELSE 0 END), 0) AS used_micros,
       COALESCE(SUM(CASE WHEN status = 'reserved' THEN reserved_cost_micros ELSE 0 END), 0) AS reserved_micros
     FROM provider_cost_reservations WHERE user_id = ?1 AND period_start = ?2 AND status IN ('reserved', 'settled')`
  ).bind(userId, cycleStart).first<{ used_micros: number; reserved_micros: number }>();
  const isPro = (user as { plan?: string }).plan === "pro";
  const estimatedPlanPriceUsd = isPro ? 19 : 0;
  const unreportedAssemblyAI = await db.prepare(
    `SELECT COUNT(*) AS count FROM provider_usage_sessions
     WHERE user_id = ?1 AND reported_at IS NULL AND issued_at >= ?2`
  ).bind(userId, cycleStart).first<{ count: number }>();
  const recentProviderUsage = await db.prepare(
    `SELECT provider, request_kind, model, usage_kind, input_tokens, output_tokens,
       cache_write_tokens, cache_read_tokens, web_search_requests, quantity, cost_micros, usage_status, created_at
     FROM provider_usage_events WHERE user_id = ?1 ORDER BY created_at DESC LIMIT 100`
  ).bind(userId).all();
  return {
    user,
    balances: balances.results,
    credit_activity: activity.results,
    tasks: tasks.results,
    provider_budget_current_cycle: isPro ? {
      limit_usd: providerBudgetLimitMicros / 1_000_000,
      used_usd: Number(providerBudget?.used_micros ?? 0) / 1_000_000,
      reserved_usd: Number(providerBudget?.reserved_micros ?? 0) / 1_000_000,
      remaining_usd: Math.max(0, providerBudgetLimitMicros - Number(providerBudget?.used_micros ?? 0) - Number(providerBudget?.reserved_micros ?? 0)) / 1_000_000,
    } : null,
    provider_cost_current_cycle_usd: Object.fromEntries(providerUsage.results.map((row: any) => [row.provider, row.cost_micros / 1_000_000])),
    estimated_current_cycle_plan_price_usd: estimatedPlanPriceUsd,
    estimated_current_cycle_contribution_before_fees_tax_and_infrastructure_usd: isPro
      ? Math.round((estimatedPlanPriceUsd - providerCostMicros / 1_000_000) * 1_000_000) / 1_000_000
      : null,
    unreported_assemblyai_sessions: unreportedAssemblyAI?.count ?? 0,
    provider_usage: recentProviderUsage.results,
  };
}

export async function getAdminEvents(db: D1Database, limit = 100, nowSeconds = Math.floor(Date.now() / 1000)) {
  const [billing, admin, operational, providerUsage, unreportedAssemblyAI, ownerAlerts] = await Promise.all([
    db.prepare(
      `SELECT event_type, processing_status, attempt_count, received_at, processed_at
       FROM stripe_webhook_events ORDER BY received_at DESC LIMIT ?1`
    ).bind(limit).all(),
    db.prepare(
      `SELECT a.action, a.target_user_id, a.created_at, u.email AS admin_email
       FROM admin_audit_events a JOIN users u ON u.id = a.admin_user_id
       ORDER BY a.created_at DESC LIMIT ?1`
    ).bind(limit).all(),
    db.prepare(
      `SELECT user_id, provider, event_type, status_code, created_at
       FROM operational_events ORDER BY created_at DESC LIMIT ?1`
    ).bind(limit).all(),
    db.prepare(
      `SELECT provider, COUNT(*) AS requests, SUM(cost_micros) AS cost_micros,
        SUM(CASE WHEN usage_status = 'partial' THEN 1 ELSE 0 END) AS partial_events
       FROM provider_usage_events WHERE created_at >= ?1 GROUP BY provider`
    ).bind(utcMonthStart(nowSeconds)).all(),
    db.prepare(
      `SELECT COUNT(*) AS count FROM provider_usage_sessions WHERE reported_at IS NULL AND issued_at >= ?1`
    ).bind(utcMonthStart(nowSeconds)).first<{ count: number }>(),
    db.prepare(
      `SELECT alert_type, period_key, threshold_value, observed_value, status, attempt_count, created_at, sent_at
       FROM owner_alerts ORDER BY created_at DESC LIMIT ?1`
    ).bind(limit).all(),
  ]);
  return {
    billing_webhooks: billing.results,
    admin_activity: admin.results,
    operational_errors: operational.results,
    provider_usage_this_month: providerUsage.results,
    unreported_assemblyai_sessions: unreportedAssemblyAI?.count ?? 0,
    owner_alerts: ownerAlerts.results,
  };
}

function utcMonthStart(nowSeconds: number): number {
  const now = new Date(nowSeconds * 1000);
  return Math.floor(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), 1) / 1000);
}

export const ADMIN_PAGE = `<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Spooky Admin</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#101014;color:#eeeef2;font:15px/1.5 "Segoe UI",system-ui,sans-serif}main{max-width:1180px;margin:auto;padding:32px 20px}h1{margin:0;font-size:28px}h2{font-size:18px}.muted{color:#a4a4b2}.row{display:flex;gap:12px;align-items:center;flex-wrap:wrap}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin:22px 0}.card,section{background:#1b1b23;border:1px solid #30303b;border-radius:12px;padding:16px}.value{font-size:28px;font-weight:700}input,button{background:#111117;color:#eee;border:1px solid #454552;border-radius:8px;padding:10px;font:inherit}button{cursor:pointer;background:#5146e5;border:0}table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:10px;border-bottom:1px solid #30303b;vertical-align:top}td button{padding:6px 10px}.scroll{overflow:auto}pre{white-space:pre-wrap;word-break:break-word}.hidden{display:none}.error{color:#ff9b9b}#login{max-width:420px;margin:12vh auto}.split{display:grid;grid-template-columns:1fr 1fr;gap:16px}@media(max-width:720px){.split{grid-template-columns:1fr}}
</style></head><body><main>
<section id="login"><h1>Spooky Admin</h1><p class="muted">Sign in with an owner-approved email.</p><div id="email-step"><input id="email" type="email" placeholder="Owner email" autocomplete="email"><button id="send">Send code</button></div><div id="code-step" class="hidden"><input id="code" inputmode="numeric" maxlength="6" placeholder="6-digit code"><button id="verify">Verify</button></div><p id="login-error" class="error"></p></section>
<div id="app" class="hidden"><div class="row"><div><h1>Spooky Admin</h1><span id="owner" class="muted"></span></div><button id="pause-toggle">Pause new Claude requests</button><button id="refresh">Refresh</button><button id="signout">Sign out</button></div><p id="pause-notice" class="muted">Emergency control: pauses new Claude questions and task requests before they reserve credits. Requests already in progress may finish.</p>
<div id="cards" class="grid"></div><div class="split"><section><h2>Users</h2><div class="row"><input id="search" placeholder="Search email or user ID"><button id="search-button">Search</button></div><div class="scroll"><table><thead><tr><th>User</th><th>Plan</th><th>Billing</th><th>Joined</th><th></th></tr></thead><tbody id="users"></tbody></table></div></section><section><h2>Billing, operations and owner activity</h2><div id="events"></div></section></div><section id="details" class="hidden"><h2>Account detail</h2><p class="muted">Provider cost and the contribution estimate for the current billing cycle use recorded app-side usage and the $19 plan price. The estimate subtracts provider usage only; it excludes card fees, tax, infrastructure, refunds, unreported usage, and other costs. Compare it with Stripe and provider invoices before making pricing decisions.</p><pre id="detail-json"></pre></section></div></main>
<script>
let token=sessionStorage.getItem('spooky_admin_token')||'';let email=sessionStorage.getItem('spooky_admin_email')||'';const $=id=>document.getElementById(id);const fmt=v=>v?new Date(v*1000).toLocaleString():'—';const money=v=>'$'+Number(v||0).toFixed(2);const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function api(path,options={}){const r=await fetch(path,{...options,headers:{'content-type':'application/json',...(token?{authorization:'Bearer '+token}:{}),...(options.headers||{})}});if(r.status===401||r.status===403)throw new Error('Access denied. Sign in with an approved owner email.');const data=await r.json();if(!r.ok)throw new Error(data.error?.message||'Request failed');return data}
async function loginStart(){try{await api('/admin/auth/start',{method:'POST',body:JSON.stringify({email:$('email').value})});$('email-step').classList.add('hidden');$('code-step').classList.remove('hidden');$('login-error').textContent='Code sent if this email is an approved admin.'}catch(e){$('login-error').textContent=e.message}}
async function loginVerify(){try{const result=await api('/admin/auth/verify',{method:'POST',body:JSON.stringify({email:$('email').value,code:$('code').value,device_label:'Spooky Admin'})});token=result.session_token;email=result.account.email;sessionStorage.setItem('spooky_admin_token',token);sessionStorage.setItem('spooky_admin_email',email);await load()}catch(e){$('login-error').textContent=e.message}}
function card(label,value){return '<div class="card"><div class="muted">'+label+'</div><div class="value">'+(value??0)+'</div></div>'}
async function load(){try{const [o,e]=await Promise.all([api('/admin/api/overview'),api('/admin/api/events')]);$('login').classList.add('hidden');$('app').classList.remove('hidden');$('owner').textContent=email+' · refreshed '+new Date().toLocaleTimeString();$('pause-toggle').textContent=o.claude_requests_paused?'Resume new Claude requests':'Pause new Claude requests';$('pause-toggle').style.background=o.claude_requests_paused?'#a33d49':'';const u=o.users;$('cards').innerHTML=card('Users',u.total_users)+card('Pro',u.pro_users)+card('Free',u.free_users)+card('Estimated MRR · USD',money(o.estimated_mrr_usd))+card('Recorded provider cost · UTC month',money(o.provider_cost_this_month_usd))+card('Unreported AssemblyAI token sessions',o.unreported_assemblyai_sessions)+card('Past due',u.past_due)+card('Canceling',u.canceling)+card('Failed webhooks',o.failed_webhooks)+card('Provider/Worker errors · 24h',o.operational_failures_24h)+card('Claude requests',o.claude_requests_paused?'PAUSED':'RUNNING')+card('Question credits used · 30d',o.credits_last_30_days.question)+card('Task credits used · 30d',o.credits_last_30_days.task);$('events').innerHTML='<h3>Provider usage and estimated cost · UTC month</h3><p class="muted">Anthropic token and web-search rates, ElevenLabs characters, and reported AssemblyAI session seconds. Compare against provider invoices. Unreported sessions include unused prefetched tokens.</p><pre>'+esc(JSON.stringify(e.provider_usage_this_month,null,2))+'</pre><h3>Provider and Worker errors</h3><pre>'+esc(JSON.stringify(e.operational_errors,null,2))+'</pre><h3>Owner email alerts</h3><p class="muted">Spend and error alerts are notification only; they never stop customer requests.</p><pre>'+esc(JSON.stringify(e.owner_alerts,null,2))+'</pre><h3>Stripe webhooks</h3><pre>'+esc(JSON.stringify(e.billing_webhooks,null,2))+'</pre><h3>Admin access</h3><pre>'+esc(JSON.stringify(e.admin_activity,null,2))+'</pre>';await searchUsers()}catch(err){if(token){sessionStorage.clear();token=''}$('login').classList.remove('hidden');$('app').classList.add('hidden');$('login-error').textContent=err.message}}
async function togglePause(){try{const overview=await api('/admin/api/overview');await api('/admin/api/requests/pause',{method:'POST',body:JSON.stringify({paused:!overview.claude_requests_paused})});await load()}catch(e){$('login-error').textContent=e.message}}
async function searchUsers(){const q=encodeURIComponent($('search').value||'');const data=await api('/admin/api/users?q='+q);$('users').innerHTML=data.users.map(u=>'<tr><td>'+esc(u.email)+'<br><small>'+esc(u.id)+'</small></td><td>'+esc(u.plan)+'</td><td>'+esc(u.stripe_subscription_status)+'<br>'+(u.cancel_at_period_end?'Canceling':'')+'</td><td>'+fmt(u.created_at)+'</td><td><button data-id="'+esc(u.id)+'">View</button></td></tr>').join('');document.querySelectorAll('[data-id]').forEach(b=>b.onclick=()=>showUser(b.dataset.id))}
async function showUser(id){const d=await api('/admin/api/users/'+encodeURIComponent(id));$('details').classList.remove('hidden');$('detail-json').textContent=JSON.stringify(d,null,2);$('details').scrollIntoView({behavior:'smooth'})}
$('send').onclick=loginStart;$('verify').onclick=loginVerify;$('refresh').onclick=load;$('pause-toggle').onclick=togglePause;$('search-button').onclick=searchUsers;$('search').onkeydown=e=>{if(e.key==='Enter')searchUsers()};$('signout').onclick=async()=>{try{await api('/admin/auth/revoke',{method:'POST'})}catch{}sessionStorage.removeItem('spooky_admin_token');sessionStorage.removeItem('spooky_admin_email');location.reload()};if(token)load();
</script></body></html>`;
