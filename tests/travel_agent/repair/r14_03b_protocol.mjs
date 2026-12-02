import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import {test} from "node:test";

test("only current map frame and bounded, complete, distinct POIs can select results", async () => {
  const source = await readFile(new URL("../../../frontend/chat/tasks/map/frame-client.js",import.meta.url),"utf8");
  const {mapFrame} = await import("data:text/javascript;base64,"+Buffer.from(source).toString("base64"));
  const sent = [], results = [], selected = [];
  const port = "9876", origin = "http://localhost:"+port;
  const contentWindow = {postMessage(msg,target) { assert.equal(target,origin); sent.push(msg); }};
  const element = () => ({remove(){},addEventListener(){},contentWindow});
  let receive;
  globalThis.document = {createElement:element};
  globalThis.window = {addEventListener(_,handler){receive=handler;}};
  globalThis.location = {port};
  globalThis.fetch = async () => ({ok:true,json:async()=>({key:"k",grant:"g"})});
  const client = mapFrame({replaceChildren(){}},{after(){}},{enabled:true},()=>{},
    (status,places)=>results.push({status,places}),id=>selected.push(id));
  await new Promise(resolve=>setImmediate(resolve));
  const send = (data,source=contentWindow,from=origin)=>receive({source,origin:from,data});
  send({type:"map-ready"});
  send({type:"map-loaded"});
  client.sendSearchRequest("甲秀楼");
  const stale = sent.at(-1).request_id;
  client.sendSearchRequest("青岩古镇");
  const id = sent.at(-1).request_id;
  const place = {point_id:"amap:B1",source:"amap_poi",provider_id:"B1",label:"协议测试",
    longitude:106,latitude:26,coordinate_system:"GCJ02",city:"",district:"",address:"",poi_type:""};
  const msg = {type:"place-search-results",request_id:id,status:"ok",places:[place]};
  const count = results.length;
  send(msg,{}); send(msg,contentWindow,"http://localhost:12"); send({...msg,request_id:stale});
  for (const places of [[{...place,longitude:181}],[{...place,label:"x".repeat(121)}],
    [place,place],Array(11).fill(place),[{...place,extra:1}],[{...place,source:"catalog"}]]) send({...msg,places});
  assert.equal(results.length,count);
  send(msg); send(msg);
  assert.equal(results.length,count+1);
  send({type:"place-selected",request_id:id,point_id:"amap:unknown"});
  assert.deepEqual(selected,[]);
  send({type:"place-selected",request_id:id,point_id:"amap:B1"});
  assert.deepEqual(selected,["amap:B1"]);
  client.resetSearch();
  send(msg);
  assert.equal(results.at(-1).status,"idle");
  client.destroy();
});
