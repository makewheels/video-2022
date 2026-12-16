import { render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const playerHandlers: Record<string, Array<() => void>> = {};
const mockPlayer = {
  el: vi.fn(() => document.createElement('div')),
  src: vi.fn(),
  on: vi.fn((event: string, handler: () => void) => {
    playerHandlers[event] ??= [];
    playerHandlers[event].push(handler);
  }),
  off: vi.fn((event: string, handler: () => void) => {
    playerHandlers[event] = (playerHandlers[event] || []).filter((item) => item !== handler);
  }),
  currentTime: vi.fn(() => 12.345),
  paused: vi.fn(() => false),
  volume: vi.fn(() => 1),
  muted: vi.fn(),
  getChild: vi.fn(),
  isFullWindow: false,
  enterFullWindow: vi.fn(() => {
    mockPlayer.isFullscreen.mockReturnValue(true);
    mockPlayer.isFullWindow = true;
    playerHandlers.enterFullWindow?.forEach(handler => handler());
  }),
  exitFullWindow: vi.fn(() => {
    mockPlayer.isFullscreen.mockReturnValue(false);
    mockPlayer.isFullWindow = false;
    playerHandlers.exitFullWindow?.forEach(handler => handler());
  }),
  isFullscreen: vi.fn(() => false),
  exitFullscreen: vi.fn(),
  requestFullscreen: vi.fn(),
  isDisposed: vi.fn(() => false),
  dispose: vi.fn(),
  videoWidth: vi.fn(() => 1280),
  videoHeight: vi.fn(() => 720),
  play: vi.fn(),
  pause: vi.fn(),
};

vi.mock('video.js', () => ({
  default: vi.fn(() => mockPlayer),
}));

vi.mock('../../src/utils/api', () => ({
  default: { post: vi.fn() },
}));

import videojs from 'video.js';
import api from '../../src/utils/api';
import VideoPlayer from '../../src/components/VideoPlayer';

async function flushPromises() {
  await Promise.resolve();
  await Promise.resolve();
}

describe('VideoPlayer', () => {
  const originalVisibilityState = document.visibilityState;
  const originalSendBeacon = navigator.sendBeacon;

  beforeEach(() => {
    vi.useFakeTimers();
    vi.clearAllMocks();
    mockPlayer.el.mockReturnValue(document.createElement('div'));
    mockPlayer.getChild.mockReset();
    Object.keys(playerHandlers).forEach((key) => delete playerHandlers[key]);
    vi.mocked(api.post).mockImplementation((url: string) => {
      if (url === '/playback/start') {
        return Promise.resolve({ data: { data: { playbackSessionId: 'ps_001' } } });
      }
      return Promise.resolve({ data: { data: {} } });
    });
    Object.defineProperty(navigator, 'sendBeacon', {
      configurable: true,
      value: vi.fn(() => true),
    });
    Object.defineProperty(document, 'visibilityState', {
      configurable: true,
      value: 'visible',
    });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    mockPlayer.isFullscreen.mockReturnValue(false);
    document.head.querySelector('meta[data-test-viewport]')?.remove();
    Object.defineProperty(document, 'visibilityState', {
      configurable: true,
      value: originalVisibilityState,
    });
    Object.defineProperty(navigator, 'sendBeacon', {
      configurable: true,
      value: originalSendBeacon,
    });
  });

  describe('mobile rotation', testMobileRotation);
  describe('player dimensions', testPlayerDimensions);

  it('sends playback heartbeats with playbackSessionId and exits on unmount', async () => {
    const { unmount } = render(
      <VideoPlayer src="https://example.com/video.m3u8" videoId="v_1" watchId="w_1" />,
    );

    await flushPromises();
    await vi.advanceTimersByTimeAsync(15000);
    await flushPromises();

    expect(api.post).toHaveBeenCalledWith('/playback/heartbeat', expect.objectContaining({
      playbackSessionId: 'ps_001',
      currentTimeMs: 12345,
      isPlaying: true,
      resolution: '720p',
    }));

    unmount();
    await flushPromises();

    expect(api.post).toHaveBeenCalledWith('/playback/exit', expect.objectContaining({
      playbackSessionId: 'ps_001',
      currentTimeMs: 12345,
      exitType: 'NAVIGATE_AWAY',
      resolution: '720p',
    }));
  });

  it('uses sendBeacon when the page becomes hidden', async () => {
    render(
      <VideoPlayer src="https://example.com/video.m3u8" videoId="v_2" watchId="w_2" />,
    );

    await flushPromises();
    Object.defineProperty(document, 'visibilityState', {
      configurable: true,
      value: 'hidden',
    });
    document.dispatchEvent(new Event('visibilitychange'));

    expect(navigator.sendBeacon).toHaveBeenCalledWith(
      '/playback/exit',
      expect.any(Blob),
    );
  });
  it.each([
    ['ArrowLeft', 7.345], ['ArrowRight', 17.345], ['j', 2.345], ['l', 22.345],
  ])('preserves %s seek offsets and prevents default', (key, expected) => {
    const { unmount } = render(
      <VideoPlayer src="https://example.com/video.m3u8" videoId="v_key" watchId="w_key" />,
    );
    const event = new KeyboardEvent('keydown', { key, cancelable: true });
    document.dispatchEvent(event);
    expect(event.defaultPrevented).toBe(true);
    expect(mockPlayer.currentTime).toHaveBeenLastCalledWith(expect.closeTo(expected, 3));
    unmount();
  });

  it('leaves input typing and unknown keys unchanged', () => {
    const { unmount } = render(
      <VideoPlayer src="https://example.com/video.m3u8" videoId="v_key" watchId="w_key" />,
    );
    const input = document.createElement('input');
    document.body.append(input);
    const typing = new KeyboardEvent('keydown', { key: 'k', bubbles: true, cancelable: true });
    input.dispatchEvent(typing);
    const unknown = new KeyboardEvent('keydown', { key: 'toString', cancelable: true });
    document.dispatchEvent(unknown);
    expect(typing.defaultPrevented).toBe(false);
    expect(unknown.defaultPrevented).toBe(false);
    expect(mockPlayer.play).not.toHaveBeenCalled();
    expect(mockPlayer.pause).not.toHaveBeenCalled();
    input.remove();
    unmount();
  });

});

function testMobileRotation() {
  it('rotates the whole WeChat player in portrait and maps seek touches down the screen', () => {
    vi.stubGlobal('navigator', Object.create(navigator, {
      userAgent: { value: 'Android MicroMessenger' },
    }));
    const viewport = Object.assign(new EventTarget(), { width: 390, height: 710 });
    vi.stubGlobal('visualViewport', viewport);
    const root = mockPlayer.el();
    const original = vi.fn(() => 0.5);
    const seek = {
      calculateDistance: original as (event: object) => number,
      el: () => ({ getBoundingClientRect: () => ({ top: 50, height: 600 }) }),
    };
    mockPlayer.getChild.mockReturnValue({
      getChild: (name: string) => name === 'progressControl' ? { getChild: () => seek } : undefined,
    });
    const { rerender, unmount } = render(
      <VideoPlayer src="a.m3u8" videoId="a" watchId="a" />,
    );
    expect(root.classList.contains('vjs-rotated')).toBe(false);
    mockPlayer.requestFullscreen();
    expect(root.classList.contains('vjs-rotated')).toBe(true);
    expect(root.style.getPropertyValue('--player-width')).toBe('710px');
    expect(root.style.getPropertyValue('--player-height')).toBe('390px');
    expect(seek.calculateDistance({ changedTouches: [{ clientY: 200 }] })).toBe(0.25);
    expect(seek.calculateDistance({ clientY: 700 })).toBe(1);
    Object.assign(viewport, { width: 710, height: 390 });
    viewport.dispatchEvent(new Event('resize'));
    expect(root.classList.contains('vjs-rotated')).toBe(false);
    expect(seek.calculateDistance).toBe(original);
    Object.assign(viewport, { width: 390, height: 720 });
    window.dispatchEvent(new Event('resize'));
    expect(root.style.getPropertyValue('--player-width')).toBe('720px');
    mockPlayer.exitFullscreen();
    expect(root.classList.contains('vjs-rotated')).toBe(false);
    expect(root.style.getPropertyValue('--player-width')).toBe('');
    mockPlayer.requestFullscreen();
    rerender(<VideoPlayer src="b.m3u8" videoId="b" watchId="b" />);
    expect(mockPlayer.isFullWindow).toBe(false);
    expect(root.classList.contains('vjs-rotated')).toBe(false);
    expect(seek.calculateDistance).toBe(original);
    unmount();
  });

  it.each(['Android Chrome', 'iPhone', 'Desktop'])('checks metadata and fullscreen for %s', userAgent => {
    vi.stubGlobal('navigator', Object.create(navigator, { userAgent: { value: userAgent } }));
    vi.stubGlobal('innerWidth', 375);
    vi.stubGlobal('innerHeight', 700);
    const { unmount } = render(<VideoPlayer src="a.m3u8" videoId="a" watchId="a" />);
    const root = mockPlayer.el();
    mockPlayer.isFullscreen.mockReturnValue(true);
    mockPlayer.videoWidth.mockReturnValueOnce(360);
    playerHandlers.fullscreenchange?.forEach(handler => handler());
    expect(root.classList.contains('vjs-rotated')).toBe(false);
    playerHandlers.loadedmetadata.forEach(handler => handler());
    expect(root.classList.contains('vjs-rotated')).toBe(userAgent !== 'Desktop');
    mockPlayer.isFullscreen.mockReturnValue(false);
    playerHandlers.fullscreenchange?.forEach(handler => handler());
    expect(root.classList.contains('vjs-rotated')).toBe(false);
    unmount();
  });

  it('exits the same full window after turning Android Chrome sideways and leaves portrait videos native', () => {
    vi.stubGlobal('navigator', Object.create(navigator, { userAgent: { value: 'Android Chrome' } }));
    vi.stubGlobal('innerWidth', 390);
    vi.stubGlobal('innerHeight', 800);
    const { requestFullscreen, exitFullscreen } = mockPlayer;
    const { unmount } = render(<VideoPlayer src="a.m3u8" videoId="a" watchId="a" />);
    mockPlayer.requestFullscreen();
    expect(mockPlayer.isFullWindow).toBe(true);
    vi.stubGlobal('innerWidth', 800);
    vi.stubGlobal('innerHeight', 390);
    window.dispatchEvent(new Event('resize'));
    mockPlayer.exitFullscreen();
    expect(mockPlayer.isFullWindow).toBe(false);
    expect(exitFullscreen).not.toHaveBeenCalled();
    vi.stubGlobal('innerWidth', 390);
    vi.stubGlobal('innerHeight', 800);
    mockPlayer.videoWidth.mockReturnValueOnce(360);
    mockPlayer.requestFullscreen();
    expect(requestFullscreen).toHaveBeenCalledOnce();
    mockPlayer.exitFullscreen();
    expect(exitFullscreen).toHaveBeenCalledOnce();
    unmount();
  });

}

function testPlayerDimensions() {
  it('keeps Android WeChat fullscreen inside the page and restores it on unmount', () => {
    vi.stubGlobal('navigator', Object.create(navigator, {
      userAgent: { value: 'Mozilla/5.0 (Linux; Android 14) MicroMessenger/8.0' },
    }));
    const { requestFullscreen, exitFullscreen } = mockPlayer;
    const { unmount } = render(
      <VideoPlayer src="https://example.com/test.m3u8" videoId="v_1" watchId="w_1" />,
    );
    mockPlayer.requestFullscreen();
    mockPlayer.requestFullscreen();
    expect(mockPlayer.enterFullWindow).toHaveBeenCalledTimes(1);
    mockPlayer.exitFullscreen();
    expect(mockPlayer.exitFullWindow).toHaveBeenCalledTimes(1);
    mockPlayer.requestFullscreen();
    unmount();
    expect(mockPlayer.exitFullWindow).toHaveBeenCalledTimes(2);
    expect(requestFullscreen).not.toHaveBeenCalled();
    expect(exitFullscreen).not.toHaveBeenCalled();
    expect(mockPlayer.requestFullscreen).toBe(requestFullscreen);
  });

  it('keeps inline sizing independent of fullscreen and respects portrait metadata', () => {
    const { container } = render(
      <VideoPlayer src="https://example.com/portrait.m3u8" videoId="v_1" watchId="w_1" />,
    );
    const box = container.querySelector<HTMLElement>('[data-vjs-player]')!;
    expect(videojs).toHaveBeenCalledWith(expect.anything(), expect.objectContaining({
      fill: true, preferFullWindow: true,
    }));
    expect(box.style.aspectRatio).toBe('16 / 9');
    mockPlayer.videoWidth.mockReturnValueOnce(720);
    mockPlayer.videoHeight.mockReturnValueOnce(1280);
    playerHandlers.loadedmetadata.forEach(handler => handler());
    expect(box.style.aspectRatio).toBe('720 / 1280');
  });

  it.each([1, 1.5])('restores viewport after fullscreen at scale %s', (scale) => {
    const meta = document.createElement('meta');
    meta.name = 'viewport';
    meta.dataset.testViewport = '';
    const original = 'width=device-width, initial-scale=1';
    meta.content = original;
    document.head.append(meta);
    vi.stubGlobal('visualViewport', { scale });
    vi.stubGlobal('navigator', Object.create(navigator, { maxTouchPoints: { value: 1 }, userAgent: { value: 'Android Chrome' } }));
    const { unmount } = render(
      <VideoPlayer src="https://example.com/v.m3u8" videoId="v_1" watchId="w_1" />,
    );
    const change = (full: boolean) => {
      mockPlayer.isFullscreen.mockReturnValue(full);
      playerHandlers.fullscreenchange.forEach(handler => handler());
    };
    change(true);
    change(false);
    expect(meta.content).toBe(scale === 1 ? original + ', maximum-scale=1' : original);
    vi.advanceTimersByTime(500);
    expect(meta.content).toBe(original);
    change(true);
    change(false);
    unmount();
    expect(meta.content).toBe(original);
  });
}
