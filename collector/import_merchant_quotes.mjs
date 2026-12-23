// Bulk importer for source-authorized exports. No network requests.
// node collector/import_merchant_quotes.mjs export.csv public/data/merchant-observations.json --authorized=priceai.cc
import fs from 'node:fs';
import {pathToFileURL} from 'node:url';
const SOURCES=['priceai.cc','aiprice.club','hmd.ngo'],TARGET=667;
const SKUS=new Set(['gpt-plus-recharge','gpt-pro-5x','gpt-pro-20x','claude-pro','claude-max-5x','gemini-pro','gemini-ultra-5x','gemini-ultra-20x','grok-plus','grok-premium','grok-super','cursor-monthly','github-copilot-pro','team-seat','api-coding-plan']);
const str=v=>typeof v==='string'?v.trim():'';
const key=q=>JSON.stringify([q.source,q.sku,str(q.merchant).toLowerCase(),str(q.scope).toLowerCase()]);
const validTime=v=>typeof v==='string'&&/^\d{4}-\d\d-\d\dT/.test(v)&&/(Z|[+-]\d\d:\d\d)$/.test(v)&&Number.isFinite(Date.parse(v));
export function parseCSV(text){
 const rows=[];let row=[],cell='',quoted=false;
 for(let i=0;i<text.length;i++){const c=text[i];if(quoted){if(c==='"'&&text[i+1]==='"'){cell+='"';i++;}else if(c==='"')quoted=false;else cell+=c;}
 else if(c==='"'&&!cell)quoted=true;else if(c===','){row.push(cell);cell='';}else if(c==='\n'){row.push(cell.replace(/\r$/,''));rows.push(row);row=[];cell='';}else cell+=c;}
 if(quoted)throw Error('unterminated quote');if(cell||row.length){row.push(cell.replace(/\r$/,''));rows.push(row);}
 const names=(rows.shift()||[]).map(n=>n.replace(/^\uFEFF/,'').trim());if(!names.length||new Set(names).size!==names.length)throw Error('invalid header');
 return rows.filter(r=>r.some(Boolean)).map(r=>{if(r.length!==names.length)throw Error('column mismatch');return Object.fromEntries(names.map((n,i)=>[n,r[i]]));});
}
export function validate(row,allow){
 const source=str(row.source),sku=str(row.sku),merchant=str(row.merchant),scope=str(row.scope),url=str(row.url),cny=Number(row.cny);
 if(!SOURCES.includes(source)||!allow.has(source))throw Error('source not authorized for this export');
 if(!SKUS.has(sku))throw Error('unknown or nonstandard SKU');
 if(!merchant||!scope||merchant.length>120||scope.length>160)throw Error('missing or excessive description');
 if(row.currency!=='CNY'||row.stock!=='in_stock'||!Number.isFinite(cny)||cny<=0)throw Error('explicit in-stock CNY price required');
 if(!validTime(row.source_at))throw Error('verified source time required');
 if(!url.startsWith('https://'+source+'/')||/[\u0000-\u0020\\#]/.test(url))throw Error('source URL mismatch');
 // Only retain required public price fields, never extra contact fields.
 return {source,sku,merchant,scope,cny,source_at:row.source_at,url,checked_at:validTime(row.checked_at)?row.checked_at:row.source_at};
}
export function importQuotes(old,rows,allow){
 const incoming=rows.map(q=>validate(q,allow));const records=new Map((old.quotes||[]).map(q=>[key(q),q]));
 for(const q of incoming){const k=key(q),prev=records.get(k);if(!prev||!validTime(prev.source_at)||Date.parse(q.source_at)>=Date.parse(prev.source_at))records.set(k,q);}
 const quotas=[];for(const source of SOURCES){const by=new Map();
 for(const q of [...records.values()].filter(x=>x.source===source).sort((a,b)=>key(a).localeCompare(key(b)))){if(!by.has(q.sku))by.set(q.sku,[]);by.get(q.sku).push(q);}
 const lists=[...by.keys()].sort().map(s=>by.get(s));let n=0;while(n<TARGET&&lists.some(x=>x.length)){for(const list of lists){if(list.length&&n<TARGET){quotas.push(list.shift());n++;}}}}
 const counts=Object.fromEntries(SOURCES.map(s=>[s,quotas.filter(q=>q.source===s).length]));
 return {...old,targets:Object.fromEntries(SOURCES.map(s=>[s,TARGET])),quotes:quotas,counts,checked_at:new Date().toISOString()};
}
if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href){
 const [file,output,...flags]=process.argv.slice(2),allow=new Set(flags.filter(x=>x.startsWith('--authorized=')).map(x=>x.slice(13)));
 if(!file||!output||!allow.size)throw Error('provide authorized source export and output, then --authorized=SOURCE');
 const text=fs.readFileSync(file,'utf8'),raw=file.endsWith('.csv')?parseCSV(text):JSON.parse(text);
 const rows=Array.isArray(raw)?raw:raw.quotes;if(!Array.isArray(rows))throw Error('invalid export');
 const old=JSON.parse(fs.readFileSync(output,'utf8')),result=importQuotes(old,rows,allow);
 fs.writeFileSync(output+'.tmp',JSON.stringify(result,null,2)+'\n');fs.renameSync(output+'.tmp',output);console.log(JSON.stringify(result.counts));
}
