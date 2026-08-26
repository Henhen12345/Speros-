/* Verifies the browser-side species scorer in frontend/index.html produces
   exactly the same numbers as app/scoring/species.py, across a spread of
   months, temperatures, structures and paddy scores.

   The static build has two implementations of one rule set, so they can
   drift; this is the guard. Regenerate the vectors with:
     python -c "import tests.gen_vectors"        (see tests/fixtures/)
   then serve dist/ and run:
     node scripts/check_parity.mjs http://localhost:8771
*/
import { chromium } from 'playwright';
import fs from 'fs';
const vectors = JSON.parse(fs.readFileSync('/home/user/Speros-/tests/fixtures/species_vectors.json','utf8'));
const b = await chromium.launch({ executablePath:'/opt/pw-browsers/chromium' });
const p = await b.newPage();
const errs=[]; p.on('pageerror',e=>errs.push(e.message));
const base = process.argv[2] || 'http://localhost:8771';
await p.goto(base, {waitUntil:'domcontentloaded'});
await p.waitForTimeout(3500);
const res = await p.evaluate(async (vecs) => {
  const rules = await loadJSON('species-rules.json');
  const out = [];
  for (const v of vecs) {
    const js = scoreSpeciesLocal(v.month, v.temp_c, v.structures, v.paddy, rules);
    for (const s of js) {
      const py = v.scores[s.species];
      const diff = Math.abs(py - s.score);
      if (diff > 0.001) out.push({ ...v, species:s.species, py, js:s.score, diff:+diff.toFixed(3) });
    }
  }
  return out;
}, vectors);
console.log(`compared ${vectors.length} cases x 7 species = ${vectors.length*7} scores`);
if (res.length) {
  console.log(`MISMATCHES: ${res.length}`);
  console.log(JSON.stringify(res.slice(0,8), null, 1));
  const worst = Math.max(...res.map(r=>r.diff));
  console.log('worst delta:', worst);
} else console.log('EXACT MATCH — the browser scorer equals the Python engine');
console.log(errs.length?'page errors: '+errs.join('\n'):'no page errors');
await b.close();
process.exit(res.length ? 1 : 0);
