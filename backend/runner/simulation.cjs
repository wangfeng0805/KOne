'use strict';
// An ephemeral loopback-only test site. No configurable URL, credentials or upstream.
const http = require('node:http');
const example = require('./transfer.example.json');

async function simulation(fault = {}) {
  const config = {
    ...example, authorized: true, remaining: fault.remaining ?? example.remaining,
    account: 'SIM-ACCOUNT', card: 'SIM-CARD', recipient: 'SIM-RECEIVER',
  };
  let writes = 0;
  const server = http.createServer(async (req, res) => {
    const url = new URL(req.url, 'http://localhost');
    res.setHeader('Cache-Control', 'no-store');
    if (url.pathname === config.loginApi && req.method === 'POST') {
      res.setHeader('Set-Cookie', 'session=SIM-SECRET; HttpOnly; SameSite=Strict; Path=/');
      return res.end('ok');
    }
    if (req.headers.cookie !== 'session=SIM-SECRET') {
      res.setHeader('Content-Type', 'text/html;charset=utf-8');
      return res.end(`<button id="login" onclick="fetch('/session',{method:'POST'}).then(()=>location.reload())">模拟登录</button>`);
    }
    if (url.pathname === config.api && req.method === 'POST') {
      writes++;
      res.writeHead(fault.http || 200, { 'Content-Type': 'application/json' });
      return res.end(JSON.stringify({
        code: fault.code ?? 0, internal: 'SIM-SECRET',
        data: { ownerId: fault.wrongResult ? config.account : config.recipient, remaining: config.remaining },
      }));
    }
    const lang = url.searchParams.get('lang');
    const en = lang === 'en-US';
    const owner = writes && !fault.stale ? config.recipient : config.account;
    const success = en ? 'Transfer successful' : '转赠成功';
    const show = !fault.mute && !fault.reloadNotice && !fault.staleNotice;
    res.setHeader('Content-Type', 'text/html;charset=utf-8');
    res.end(`<!doctype html><html lang="${en ? 'en-US' : 'zh-CN'}"><meta charset="utf-8">
      <style>body{font:16px system-ui;color:#173557;background:#f0f4f8}
        main{margin:24px auto;padding:20px;max-width:550px;background:white}
        button,input{font:inherit;padding:7px;margin:5px 0}button{color:white;background:#124ea1}
        h1{font-size:22px}small{color:#815500}</style>
      <div id="account">${config.account}</div>
      <main id="panel"><small>${en ? 'SIMULATION' : '本机模拟'}</small>
        <h1>${fault.wrongLanguage ? 'Wrong' : config.languages[lang]}</h1>
        <p>${en ? 'Pass' : '卡号'} <b id="card">${writes && fault.swap ? "SIM-OTHER" : config.card}</b></p>
        <p>${en ? 'Owner' : '持有人'} <b id="owner">${owner}</b></p>
        <p>${en ? 'Remaining' : '剩余次数'} <b id="${writes && fault.missing ? "unavailable" : "remaining"}">${writes && fault.deduct ? 8 : config.remaining}</b></p>
        <span class="private">SIM-SECRET</span><br>
        <label>${en ? 'Recipient' : '受赠人'} <input id="recipient"></label>
        <button id="save">${en ? 'Save' : '确认保存'}</button>
        ${fault.staleNotice || (writes && fault.reloadNotice) ? '<div id="notice">' + success + '</div>' : ''}
      </main>
      <script>document.querySelector('#save').onclick=()=>fetch('/api/cards/transfer',{
        method:'POST',headers:{'Content-Type':'application/json','X-Internal':'SIM-SECRET'},
        body:JSON.stringify({cardId:document.querySelector('#card').innerText,
        recipientId:${fault.wrongRecipient ? "'OTHER'" : "document.querySelector('#recipient').value"}})
      }).then(r => r.json()).then(data => {
        if (data.code !== 0) return;
        if (${!!fault.navigate}) return location.reload();
        if (!${show}) return;
        const notice = document.createElement('div');
        notice.id = 'notice';
        notice.hidden = ${!!fault.hiddenNotice};
        notice.textContent = '${fault.failedNotice ? "未" : ""}${success}';
        const show = () => document.querySelector('#panel').appendChild(notice);
        if (${!!fault.delayed}) return setTimeout(show, 1500);
        show();
        if (${!!fault.transient}) setTimeout(() => { notice.remove(); window.noticeRemoved=true }, 150);
      }).catch(()=>{})</script></html>`);
  });
  await new Promise((resolve, reject) => server.once('error', reject).listen(0, '127.0.0.1', resolve));
  config.url = 'http://127.0.0.1:' + server.address().port + '/transfer';
  return {
    config, get writes() { return writes; },
    close() { server.close(); server.closeAllConnections(); },
    async handoff(step, page) {
      await page.locator(step === 'login' ? '#login' : '#save').click();
    },
  };
}
module.exports = { simulation };
