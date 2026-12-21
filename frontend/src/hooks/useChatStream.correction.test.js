/**
 * Regression test for the post-stream correction display bug (2026-12-19).
 *
 * Backend grounding/capability guards run AFTER tokens are streamed, so the
 * member sees unguarded text first. The `done` event must be able to replace
 * that text with the guarded version. Previously handleDoneEvent always used
 * the locally accumulated stream, so a corrected reply still displayed the
 * original false claim.
 */
import { handleDoneEvent } from './useChatStream';
import { buildActionCards } from './useChatStream';

describe('handleDoneEvent post-stream correction', () => {
  function runDone(data, streamedText = 'UNGATED CLAIM') {
    let captured = null;
    const setMessages = (updater) => {
      const prev = [
        { id: 'u1', role: 'user', content: 'hi' },
        { id: 'a1', role: 'assistant', content: streamedText, isStreaming: true },
      ];
      captured = updater(prev);
    };
    handleDoneEvent({
      data,
      assistantId: 'a1',
      fullText: streamedText,
      setMessages,
      onDoneCallbackRef: { current: null },
      newConvId: null,
    });
    return captured.find((m) => m.id === 'a1');
  }

  it('uses backend content when the guard corrected the reply', () => {
    const msg = runDone({ content: 'GUARDED CLAIM', corrected: true });
    expect(msg.content).toBe('GUARDED CLAIM');
  });

  it('falls back to streamed text when no correction is present', () => {
    const msg = runDone({});
    expect(msg.content).toBe('UNGATED CLAIM');
  });

  it('ignores non-string content so a null field cannot blank the reply', () => {
    const msg = runDone({ content: null });
    expect(msg.content).toBe('UNGATED CLAIM');
  });

  it('clears the streaming flag', () => {
    const msg = runDone({ content: 'GUARDED CLAIM' });
    expect(msg.isStreaming).toBe(false);
  });
});
