const fs=require('fs'),vm=require('vm'),assert=require('node:assert/strict');
const html=fs.readFileSync('public/index.html','utf8');
const db=JSON.parse(fs.readFileSync('public/data/price-extrema.json','utf8'));
async function render(html,data=db){
 const E=new Map();
 function el(id){if(!E.has(id))E.set(id,{innerHTML:'',textContent:'',value:'',cbs:{},addEventListener(k,v){this.cbs[k]=v},classList:{add(){},remove(){},toggle(){}},focus(){},setAttribute(){}});return E.get(id);}
 const ctx={document:{getElementById:el,addEventListener(){},hidden:false},location:{protocol:'https:',hostname:'fixture.invalid'},localStorage:{getItem(){return null},setItem(){}},setTimeout,clearTimeout,setInterval(){},fetch:async()=>({ok:true,json:async()=>data}),console,navigator:{}};ctx.window=ctx;
 vm.runInNewContext(html.match(/<script>([\s\S]*?)<\/script>/)[1],ctx);await new Promise(r=>setImmediate(r));
 const cards=()=>[...el('sections-container').innerHTML.matchAll(/<article class="sku-card" data-id="([^"]+)">([\s\S]*?)<\/article>/g)];
 const click=(id,mode)=>el('sections-container').cbs.click({target:{closest(sel){return sel==='.mode-btn'?{getAttribute:k=>k==='data-mode-sku'?id:mode}:null}}});
 return {cards,el,click};
}
(async()=>{
 const a=await render(html);assert.equal(a.cards().length,25);assert(a.el('source-coverage').textContent.startsWith('数据 '));
 let sources=0,history=0;const byID=id=>a.cards().find(c=>c[1]===id)[2];
 for(const [_,id,card] of a.cards()){sources+=[...card.matchAll(/class="site-link/g)].length;assert.equal([...card.matchAll(/class="anchor-cell/g)].length,5);
  if(!db.price_history?.[id])continue;
  const anchors=card.match(/<div class="anchor-strip">([\s\S]*?)<div class="chart-frame"/)[1];
  for(const mode of ['h7','h30']){
    const days=mode==='h7'?7:30;const now=Date.parse(db.checked_at);const pts=Object.values(db.price_history[id]).flat().filter(p=>Date.parse(p.at)>=now-days*86400000&&Date.parse(p.at)<=now);
    if(!pts.length)continue;
    a.click(id,mode);let b=byID(id);assert(b.includes('真实历史价格曲线'));assert.equal([...b.matchAll(/data-price="/g)].length,pts.length);
    assert.equal(b.match(/<div class="anchor-strip">([\s\S]*?)<div class="chart-frame"/)[1],anchors);history++;
  }
  a.click(id,'dist');assert(byID(id).includes('五锚点价格曲线')||byID(id).includes('待核实'));
 }
 assert.equal(sources,75);assert(history>0);
 const fixture=JSON.parse(JSON.stringify(db));
 const excluded=fixture.history_retractions.find(x=>x.sku==='gpt-plus-acct'&&x.series==='merchant_low'&&x.value===29.8);
 assert(excluded&&fixture.rows['gpt-plus-acct'].sites['hmd.ngo'].previous_classification_low===29.8);
 fixture.price_history['gpt-plus-acct']={merchant_low:[excluded]};
 const oldPro=fixture.history_retractions.find(x=>x.sku==='gpt-pro-5x'&&x.series==='merchant_low'&&x.value===575);
 assert(oldPro);fixture.price_history['gpt-pro-5x'].merchant_low.push(oldPro);
 fixture.rows['gpt-pro-5x'].sites['hmd.ngo'].comparable=true;
 const oldGrok=fixture.rows['grok-plus'].sites['hmd.ngo'];oldGrok.comparable=true;oldGrok.high_comparable=true;

 const b=await render(html,fixture);
 const card=(id)=>b.cards().find(c=>c[1]===id)[2];
 for(const mode of ['h7','h30']){
   b.click('gpt-plus-acct',mode);
   assert(!card('gpt-plus-acct').includes('data-price="¥29.8"'));
   assert(!card('gpt-plus-acct').includes('真实历史价格曲线'));
   b.click('gpt-pro-5x',mode);
   assert(card('gpt-pro-5x').includes('真实历史价格曲线'));
   assert(!card('gpt-pro-5x').includes('data-price="¥575"'));
   assert(card('gpt-pro-5x').includes('data-price="¥580"'));
 }
 assert(!card('grok-plus').includes('data-price="¥48"')&&!card('grok-plus').includes('data-price="¥116"'));
 assert(card('grok-plus').includes('data-price="¥50"'));
 assert(!card('gpt-plus-acct').includes('data-mode-val="h7"')&&!card('gpt-plus-acct').includes('data-mode-val="h30"'));
 console.log(JSON.stringify({cards:25,anchors_per_card:5,source_positions:sources,verified_history_modes:history,synthetic_data_points:0}));
})().catch(e=>{console.error(e);process.exitCode=1});
