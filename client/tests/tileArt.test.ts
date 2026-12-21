import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { describe, expect, it } from 'vitest';

const publicRoot = new URL('../public/petitbeads/', import.meta.url);
const read = (name: string) => readFileSync(new URL(name, publicRoot), 'utf8');

describe('embedded PetitBeads planner', () => {
  it('ships the original entry point and all of its local scripts and styles', () => {
    const html = read('index.html');
    const references = [...html.matchAll(/(?:src|href)="([^":]+\.(?:css|js|svg))"/g)];
    expect(references).toHaveLength(8);
    for (const [, asset] of references) {
      expect(read(asset).length).toBeGreaterThan(0);
    }
    expect(html).toContain('施工图纸 PNG');
    expect(html).toContain('效果预览 PNG');
    expect(html).toContain('逐格清单 CSV');
    expect(html).toContain('type="button" class="primary" id="generate"');
    expect(read('app.js')).toContain("$('#generate').onclick = refreshPreview");
    expect(html).not.toContain('PetitBeads');
    expect(html).not.toContain('落日双峰');
    expect(html).toMatch(/id="width"[^>]+value="55"/);
    expect(html).toMatch(/id="height"[^>]+value="55"/);
    expect(html).toContain('value="both" checked');
    expect(read('example.js')).toContain('data:image/png;base64,');
  });

  it('exports the original coordinates, materials and stamp direction', () => {
    const csv = runInNewContext(read('tiles.js') + '\n' + read('engine.js') + '\n' + `
      const bounds = Beads.fit(2, 1, 2, 1);
      const pixels = new Uint8ClampedArray(72);
      for (let y = 0; y < 3; y++) {
        for (let x = 0; x < 3; x++) pixels.set([255, 255, 255, 255], (y * 6 + x) * 4);
      }
      const plan = Beads.build(pixels, bounds, { w: 2, h: 1, mode: 'stamp', base: 26, ids: [] });
      Beads.writeCSV(plan, tiles);
    `);
    expect(csv).toBe(
      '\ufeff行,列,地砖编号,地砖名称,印花,朝向（上右下左）\r\n1,1,AA,城市柏油路,绿茵交叉印花,上右下左\r\n1,2,,草地,,',
    );
  });
});
