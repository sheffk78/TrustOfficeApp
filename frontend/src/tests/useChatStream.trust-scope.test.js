import fs from 'fs';
import path from 'path';

const hookPath = path.join(process.cwd(), 'src', 'hooks', 'useChatStream.js');
const hookSrc = fs.readFileSync(hookPath, 'utf8');

describe('chat stream trust_id scoping', () => {
  it('builds request body with trust_id when a trust is active', () => {
    const start = hookSrc.indexOf('const body = { message: text }');
    expect(start).toBeGreaterThan(-1);
    const block = hookSrc.slice(start, start + 220);
    expect(block).toContain('body.conversation_id');
    expect(block).toContain('if (trustId)');
    expect(block).toContain('body.trust_id = trustId');
  });
});
