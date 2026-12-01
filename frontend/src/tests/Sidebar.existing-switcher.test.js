import fs from 'fs';
import path from 'path';

const sidebarPath = path.join(process.cwd(), 'src', 'components', 'Sidebar.js');
const sidebarSrc = fs.readFileSync(sidebarPath, 'utf8');

describe('Sidebar existing trust switcher wiring', () => {
  it('feeds the existing TrustSelector from AuthContext activeTrust', () => {
    expect(sidebarSrc).toContain('selectedTrust={activeTrust}');
  });

  it('sets the shared activeTrustId when a trust is selected', () => {
    const idx = sidebarSrc.indexOf('onSelect={(trust) =>');
    expect(idx).toBeGreaterThan(-1);
    const block = sidebarSrc.slice(idx, idx + 120);
    expect(block).toContain('setActiveTrust(trust.trust_id)');
  });
});
