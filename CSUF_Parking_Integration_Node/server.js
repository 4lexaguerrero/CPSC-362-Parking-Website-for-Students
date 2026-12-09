'use strict';
const http = require('node:http');
const fs = require('node:fs/promises');
const path = require('node:path');
const {normalize} = require('./parking.js');
const UPSTREAM = 'https://parking.fullerton.edu/ParkingLotCounts/LotCountsWithLevelWS.asmx/GetAllLotCountsWithLevel';
function createServer(fetcher = globalThis.fetch, now = Date.now) {
  let last = -Infinity, pending, result = {status:503, body:{error:'Not loaded'}};
  async function parking() {
    if (pending) return pending;
    if (now()-last < 60000) return result;
    last = now();
    pending = (async()=>{
      try {
        const r = await fetcher(UPSTREAM,{signal:AbortSignal.timeout(15000),redirect:'error'});
        if (!r.ok) throw new Error('Upstream HTTP '+r.status);
        const data = await r.json(); normalize(data);
        result = {status:200,body:data};
      } catch(e) { console.error('CSUF API:',e.message); result={status:502,body:{error:'CSUF parking data unavailable'}}; }
      return result;
    })();
    try { return await pending; } finally { pending=undefined; }
  }
  const files = {'/':'live.html','/live.html':'live.html','/demo.html':'demo.html','/demo.css':'demo.css','/demo.js':'demo.js','/parking.js':'parking.js','/parking-config.js':'parking-config.js','/parking-init.js':'parking-init.js'};
  return http.createServer(async(req,res)=>{
    res.setHeader('Cache-Control','no-store');
    if(req.method!=='GET'){res.writeHead(405);return res.end();}
    const url=req.url.split('?')[0];
    if(url==='/api/parking') {const r=await parking();res.writeHead(r.status,{'Content-Type':'application/json'});return res.end(JSON.stringify(r.body));}
    if(!Object.hasOwn(files,url)){res.writeHead(404);return res.end('Not found');}
    try {const file=files[url];const body=await fs.readFile(path.join(__dirname,file));res.writeHead(200,{'Content-Type':file.endsWith('.html')?'text/html; charset=utf-8':file.endsWith('.css')?'text/css':'text/javascript'});res.end(body);} catch {res.writeHead(500);res.end('File unavailable');}
  });
}
if(require.main===module){const server=createServer();server.on('error',e=>{console.error(e.message);process.exitCode=1;});server.listen(8080,'127.0.0.1',()=>console.log('Open http://localhost:8080/live.html — keep this window open.'));}
module.exports={createServer};
