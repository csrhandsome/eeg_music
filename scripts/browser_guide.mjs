import {HybridAudioEngine, PENTATONIC_NOTES} from "../frontend/src/logic/HybridAudioEngine.ts";
import {writeFileSync} from "node:fs";
const engine = new HybridAudioEngine(()=>({}),()=>{});
const blocks=[];
for(const i of [0,2,3,4,0]){
  engine.targetFreqHz=PENTATONIC_NOTES[i].freqHz;
  for(let j=0;j<15;j++) blocks.push(Buffer.from(engine.generateCleanLeadBlock().buffer));
}
writeFileSync("runs/browser_follow/guide.f32",Buffer.concat(blocks));
