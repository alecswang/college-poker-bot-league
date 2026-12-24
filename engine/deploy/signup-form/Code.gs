/**
 * College Poker Bot League: signup form -> team + upload token email.
 *
 * Install (once): open the signup form > ⋮ > Script editor, paste this file as Code.gs,
 * then follow SETUP.md. Runs as the form owner and sends from that Gmail account.
 *
 * What happens on each form submit:
 *   1. The answers go to the league server (POST /api/admin/teams with the admin key),
 *      which creates the team (or re-issues the token if the same person signs up again).
 *   2. The token email goes to the signup email, with the teammate on cc.
 *   3. The response is marked done. Anything that fails (server not up yet, mail quota)
 *      stays pending and the 15-minute retry picks it up, so nobody is skipped.
 */

const CONFIG = {
  SERVER_URL: 'https://league.pokerbotleague.com',
  SITE_URL: 'https://pokerbotleague.com',
  KIT_URL: 'https://pokerbotleague.com/kit/',
  DISCORD_URL: 'https://discord.gg/2YMnwurePp',
  SENDER_NAME: 'College Poker Bot League',
  SIGN_OFF: 'Alex',
  FIRST_GAMES: new Date('2026-12-28T02:00:00-08:00'),
  LAST_UPLOAD: 'Jan 10 at 11:59 PM Pacific',
  // true: each new signup's email goes only to you (subject starts with [TEST]) and the signup stays
  // pending; the 15-minute retry does nothing. Set to false to go live: the next retry then sends
  // the real email to everyone still pending, including the people you tested with.
  TEST_MODE: true,
};

// ---------- triggers ----------
function onFormSubmit(e) {
  // Also fires when someone edits their response: that re-issues the token with the new details.
  processResponse_(e.response, true);
}

function processPending() {
  if (CONFIG.TEST_MODE) return;
  const started = Date.now();
  const responses = FormApp.getActiveForm().getResponses();
  for (const r of responses) {
    if (Date.now() - started > 4.5 * 60 * 1000) break; // stay under the 6-minute limit
    if (!isDone_(r.getId())) processResponse_(r, false);
  }
}

/** Run once from the editor after the server is up: adds the submit trigger and the 15-minute retry. */
function setupTriggers() {
  ScriptApp.getProjectTriggers().forEach(t => ScriptApp.deleteTrigger(t));
  const form = FormApp.getActiveForm();
  ScriptApp.newTrigger('onFormSubmit').forForm(form).onFormSubmit().create();
  ScriptApp.newTrigger('processPending').timeBased().everyMinutes(15).create();
  Logger.log('Triggers installed. Responses already in the form will be handled by the next retry.');
}

/** Sends you one sample email with a fake token. Calls no server and creates no team. */
function previewEmail() {
  const me = Session.getEffectiveUser().getEmail();
  const mail = buildEmail_({
    names: ['Ann', 'Bo'], teamName: 'Golden Bears', token: 'EXAMPLE-TOKEN-not-real-1234', existing: false,
  });
  MailApp.sendEmail({ to: me, subject: '[PREVIEW] ' + mail.subject, body: mail.body, htmlBody: mail.html,
                      name: CONFIG.SENDER_NAME });
  Logger.log('Preview sent to ' + me);
}

/** Shows what would happen for each response, without calling the server or sending email. */
function dryRun() {
  FormApp.getActiveForm().getResponses().forEach(r => {
    const a = parse_(r);
    Logger.log(`${isDone_(r.getId()) ? 'done   ' : 'pending'} | ${a.team_name} | ${a.email}` +
               (a.teammate_email ? ` cc ${a.teammate_email}` : ''));
  });
}

// ---------- core ----------
function processResponse_(response, force) {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(30 * 1000)) return;
  try {
    const id = response.getId();
    if (!force && isDone_(id)) return;
    const a = parse_(response);
    if (!a.email || !a.team_name) { markDone_(id, { skipped: 'missing email or team name' }); return; }

    const key = props_().getProperty('ADMIN_KEY');
    if (!key) throw new Error('Set the ADMIN_KEY script property first (see SETUP.md).');
    const res = UrlFetchApp.fetch(CONFIG.SERVER_URL + '/api/admin/teams', {
      method: 'post', contentType: 'application/json', muteHttpExceptions: true,
      headers: { 'X-Admin-Key': key }, payload: JSON.stringify(a),
    });
    if (res.getResponseCode() !== 200) {
      Logger.log(`Server said ${res.getResponseCode()} for ${a.email}: ${res.getContentText().slice(0, 300)}; will retry`);
      return;
    }
    const team = JSON.parse(res.getContentText());
    const names = [firstName_(a.name)];
    if (a.teammate_email && a.teammate_name) names.push(firstName_(a.teammate_name));
    // "new token" wording only if this person already got a real token email from us
    const mailedBefore = props_().getProperty('mail_' + a.email.toLowerCase()) !== null;
    const mail = buildEmail_({ names, teamName: team.team_name, token: team.token, existing: team.existing && mailedBefore });

    const me = Session.getEffectiveUser().getEmail();
    const msg = { to: CONFIG.TEST_MODE ? me : a.email, subject: (CONFIG.TEST_MODE ? '[TEST] ' : '') + mail.subject,
                  body: mail.body, htmlBody: mail.html, name: CONFIG.SENDER_NAME };
    if (a.teammate_email && !CONFIG.TEST_MODE) msg.cc = a.teammate_email;
    MailApp.sendEmail(msg);
    if (CONFIG.TEST_MODE) {
      Logger.log(`TEST: sent team ${team.team_id} "${team.team_name}" email to you; ${a.email} stays pending`);
      return;
    }
    props_().setProperty('mail_' + a.email.toLowerCase(), String(team.team_id));
    markDone_(id, { team_id: team.team_id, to: msg.to, at: new Date().toISOString() });
    Logger.log(`Sent token for team ${team.team_id} "${team.team_name}" to ${msg.to}`);
  } finally {
    lock.releaseLock();
  }
}

function parse_(response) {
  const byTitle = {};
  response.getItemResponses().forEach(ir => {
    const v = ir.getResponse();
    byTitle[ir.getItem().getTitle().toLowerCase()] = Array.isArray(v) ? v.join(', ') : String(v || '').trim();
  });
  const find = (words, teammate) => {
    for (const t in byTitle) {
      if (words.every(w => t.includes(w)) && t.includes('teammate') === teammate) return byTitle[t];
    }
    return '';
  };
  return {
    response_id: response.getId(),
    team_name: find(['team name'], false),
    name: find(['full name'], false),
    email: (find(['email'], false) || response.getRespondentEmail() || '').trim(),
    school: find(['school'], false),
    teammate_name: find(['name'], true),
    teammate_email: find(['email'], true).trim(),
    teammate_school: find(['school'], true),
  };
}

function buildEmail_({ names, teamName, token, existing }) {
  const hi = 'Hi ' + names.filter(Boolean).join(' and ') + ',';
  const intro = existing
    ? `Here's a new upload token for ${teamName}. The old one no longer works.`
    : `You're in. ${teamName} is set up for Season 0 of the College Poker Bot League.`;
  const when = Date.now() < CONFIG.FIRST_GAMES.getTime()
    ? 'First games run Dec 28 at 2 AM Pacific.'
    : 'Games run every night at 2 AM Pacific.';
  const lines = [
    hi, '',
    intro, '',
    'Your upload token: ' + token, '',
    "It's your team's password, so keep it private. Paste it on the upload page, and use it to see your match results and hand logs.", '',
    'Starter kit and rules: ' + CONFIG.KIT_URL,
    'Upload your bot: ' + CONFIG.SERVER_URL + '/submit',
    'Your results: ' + CONFIG.SERVER_URL + '/status',
    'Discord: ' + CONFIG.DISCORD_URL, '',
    `${when} You can upload as often as you like until ${CONFIG.LAST_UPLOAD}, and the top 32 play the finals Jan 11 to 13.`, '',
    'Questions? Just reply to this email.', '',
    CONFIG.SIGN_OFF,
  ];
  const esc = s => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  const link = (label, url) => `${esc(label)} <a href="${url}">${esc(url.replace(/^https:\/\//, ''))}</a>`;
  const html = `<div style="font-family:Arial,sans-serif;font-size:14px;line-height:1.5;color:#1b1b1b">
<p>${esc(hi)}</p><p>${esc(intro)}</p>
<p>Your upload token:<br><code style="font-size:15px;background:#f2f2f2;padding:4px 8px;border-radius:4px">${esc(token)}</code></p>
<p>It's your team's password, so keep it private. Paste it on the upload page, and use it to see your match results and hand logs.</p>
<p>${link('Starter kit and rules:', CONFIG.KIT_URL)}<br>${link('Upload your bot:', CONFIG.SERVER_URL + '/submit')}<br>
${link('Your results:', CONFIG.SERVER_URL + '/status')}<br>${link('Discord:', CONFIG.DISCORD_URL)}</p>
<p>${esc(when)} You can upload as often as you like until ${esc(CONFIG.LAST_UPLOAD)}, and the top 32 play the finals Jan 11 to 13.</p>
<p>Questions? Just reply to this email.</p><p>${esc(CONFIG.SIGN_OFF)}</p></div>`;
  return { subject: existing ? `New upload token for ${teamName}` : 'Your College Poker Bot League upload token',
           body: lines.join('\n'), html };
}

function firstName_(full) { return String(full || '').trim().split(/\s+/)[0] || 'there'; }
function props_() { return PropertiesService.getScriptProperties(); }
function isDone_(id) { return props_().getProperty('done_' + id) !== null; }
function markDone_(id, info) { props_().setProperty('done_' + id, JSON.stringify(info)); }
