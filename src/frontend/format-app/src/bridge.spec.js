import { beforeEach, describe, expect, it } from 'vitest';
import { command, publish, registerCommands, resetForTest, state } from './bridge.js';

describe('format shell bridge', () => {
  beforeEach(() => resetForTest());

  it('merges nested progress patches without dropping existing labels', () => {
    publish({
      ready: true,
      progress: {
        phase: 'processing',
        message: '正在排版',
      },
    });

    expect(state.ready).toBe(true);
    expect(state.progress.phase).toBe('processing');
    expect(state.progress.message).toBe('正在排版');
    expect(state.progress.stepLabels).toHaveLength(4);
  });

  it('routes Vue commands to the registered legacy controller', () => {
    const calls = [];
    registerCommands({
      'select-type': value => calls.push(['select-type', value]),
      'start-format': () => calls.push(['start-format']),
    });

    command('select-type', 'paper');
    command('start-format');

    expect(calls).toEqual([['select-type', 'paper'], ['start-format']]);
  });
});
