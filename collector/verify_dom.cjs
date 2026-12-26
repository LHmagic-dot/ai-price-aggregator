const fs=require('fs'),vm=require('vm'),assert=require('node:assert/strict');
const html=fs.readFileSync('public/index.html','utf8');
const db=JSON.parse(fs.readFileSync('public/data/price-extrema.json','utf8'));
async function render(html){
 const E=new Map();
 function el(id){if(!E.has(id))E.set(id,{innerHTML:'',textContent:'',value:'',cbs:{},addEventListener(k,v){this.cbs[k]=v},classList:{add(){},remove(){},toggle(){}},focus(){},setAttribute(){}});return E.get(id);}
 const ctx={document:{getElementById:el,addEventListener(){},hidden:false},location:{protocol:'https:',hostname:'fixture.invalid'},localStorage:{getItem(){return null},setItem(){}},setTimeout,clearTimeout,setInterval(){},fetch:async()=>({ok:true,json:async()=>db}),console,navigator:{}};ctx.window=ctx;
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
 console.log(JSON.stringify({cards:25,anchors_per_card:5,source_positions:sources,verified_history_modes:history,synthetic_data_points:0}));
})().catch(e=>{console.error(e);process.exitCode=1});
