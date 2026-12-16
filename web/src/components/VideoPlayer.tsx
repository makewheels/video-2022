import { useEffect, useRef } from 'react';
import type FullscreenToggle from 'video.js/dist/types/control-bar/fullscreen-toggle';
import type SeekBar from 'video.js/dist/types/control-bar/progress-control/seek-bar';
import videojs from 'video.js';
import 'video.js/dist/video-js.css';
import api from '../utils/api';

interface VideoPlayerProps {
  src: string;
  poster?: string;
  seekTime?: number;
  videoId: string;
  watchId: string;
}

function getClientId(): string {
  let id = localStorage.getItem('clientId');
  if (!id) {
    id = crypto.randomUUID();
    localStorage.setItem('clientId', id);
  }
  return id;
}

function getSessionId(): string {
  let id = sessionStorage.getItem('sessionId');
  if (!id) {
    id = crypto.randomUUID();
    sessionStorage.setItem('sessionId', id);
  }
  return id;
}

function clampVolume(vol: number): number {
  return Math.min(1, Math.max(0, vol));
}

function initializePlayer(
  container: HTMLDivElement,
  src: string,
  seekTime?: number,
  poster?: string,
): ReturnType<typeof videojs> {
  const videoEl = document.createElement('video-js');
  videoEl.classList.add('vjs-big-play-centered');
  container.appendChild(videoEl);

  const player = videojs(videoEl, {
    controls: true,
    autoplay: true,
    preload: 'auto',
    fill: true,
    // Keep the same video element and controls when element fullscreen is unavailable.
    preferFullWindow: true,
    playsinline: true,
    html5: { vhs: { overrideNative: true } },
  });

  if (poster) {
    const cover = new Image();
    cover.onload = () => {
      if (!player.isDisposed()) player.poster(poster);
    };
    cover.src = poster;
  }

  // Keep the inline box in the page layout even while the player is fullscreen.
  container.style.aspectRatio = '16 / 9';
  player.on('loadedmetadata', () => {
    const width = player.videoWidth();
    const height = player.videoHeight();
    if (width && height) container.style.aspectRatio = `${width} / ${height}`;
  });

  player.src({ src, type: 'application/x-mpegURL' });

  if (seekTime && seekTime > 0) {
    player.on('loadedmetadata', () => {
      player.currentTime(seekTime);
    });
  }

  return player;
}

function setupFullscreen(player: ReturnType<typeof videojs>) {
  const ua = navigator.userAgent;
  if (!/Android|iPhone|iPod|Mobile/i.test(ua)) return guardFullscreenZoom(player);

  // Android WeChat can retain native fullscreen zoom after returning to the page.
  const wechat = /Android/i.test(ua) && /MicroMessenger/i.test(ua);
  const cleanupZoom = wechat ? undefined : guardFullscreenZoom(player);
  const root = player.el() as HTMLElement;
  const controls = player.getChild('controlBar');
  const toggle = controls?.getChild('fullscreenToggle') as FullscreenToggle | undefined;
  const seek = controls?.getChild('progressControl')?.getChild('seekBar') as SeekBar | undefined;
  const distance = seek?.calculateDistance;
  const viewport = window.visualViewport;

  // After a clockwise quarter turn, playback advances from top to bottom.
  function rotatedDistance(this: SeekBar, event: Event) {
    const { top, height } = this.el().getBoundingClientRect();
    const touch = event as TouchEvent;
    const point = touch.changedTouches?.[0] ?? touch.touches?.[0] ?? (event as MouseEvent);
    return height ? Math.max(0, Math.min(1, (point.clientY - top) / height)) : 0;
  }

  function rotationSize() {
    const width = viewport?.height || window.innerHeight;
    const height = viewport?.width || window.innerWidth;
    const videoHeight = player.videoHeight();
    if (width > height && videoHeight > 0 && player.videoWidth() > videoHeight) {
      return { width, height };
    }
  }

  function reset() {
    if (!root.classList.contains('vjs-rotated')) return;
    root.classList.remove('vjs-rotated');
    root.style.removeProperty('--player-width');
    root.style.removeProperty('--player-height');
    if (seek && distance) seek.calculateDistance = distance;
  }

  function sync() {
    const size = player.isFullscreen() && rotationSize();
    if (!size) return reset();
    root.style.setProperty('--player-width', size.width + 'px');
    root.style.setProperty('--player-height', size.height + 'px');
    root.classList.add('vjs-rotated');
    if (seek) seek.calculateDistance = rotatedDistance;
  }

  // FullWindow can change without a fullscreenchange event.
  if (wechat) toggle?.enable();
  const syncWindow = () => {
    toggle?.handleFullscreenChange();
    sync();
  };
  player.on('enterFullWindow', syncWindow);
  player.on('exitFullWindow', syncWindow);
  player.on('fullscreenchange', sync);
  player.on('loadedmetadata', sync);
  window.addEventListener('resize', sync);
  viewport?.addEventListener?.('resize', sync);

  const { requestFullscreen, exitFullscreen } = player;
  player.requestFullscreen = async (options) => {
    // Native fullscreen can force the player element to viewport dimensions.
    if (player.isFullWindow) return;
    if (!wechat && !rotationSize()) return requestFullscreen.call(player, options);
    player.enterFullWindow();
  };
  player.exitFullscreen = async () => {
    if (player.isFullWindow) player.exitFullWindow();
    else if (!wechat) return exitFullscreen.call(player);
  };
  return () => {
    if (player.isFullWindow) player.exitFullWindow();
    player.off('enterFullWindow', syncWindow);
    player.off('exitFullWindow', syncWindow);
    player.off('fullscreenchange', sync);
    player.off('loadedmetadata', sync);
    window.removeEventListener('resize', sync);
    viewport?.removeEventListener?.('resize', sync);
    cleanupZoom?.();
    reset();
    player.requestFullscreen = requestFullscreen;
    player.exitFullscreen = exitFullscreen;
  };
}

// Mobile browsers can carry landscape zoom back into the inline page even
// when the player's box has already returned to its original dimensions.
function guardFullscreenZoom(player: ReturnType<typeof videojs>) {
  const viewport = document.querySelector<HTMLMetaElement>('meta[name="viewport"]');
  if (!viewport || !window.visualViewport || !navigator.maxTouchPoints) return;

  const original = viewport.content;
  const constrained = original + ', maximum-scale=1';
  let restoreTimer: number | undefined;
  let enteredAtDefaultScale = false;

  function restore() {
    window.clearTimeout(restoreTimer);
    if (viewport?.content === constrained) viewport.content = original;
  }

  function onFullscreenChange() {
    if (player.isFullscreen()) {
      restore();
      enteredAtDefaultScale = window.visualViewport?.scale === 1;
    } else if (enteredAtDefaultScale && viewport?.content === original) {
      enteredAtDefaultScale = false;
      // Only constrain the orientation transition, never normal pinch zoom.
      viewport.content = constrained;
      restoreTimer = window.setTimeout(restore, 400);
    }
  }

  player.on('fullscreenchange', onFullscreenChange);
  return () => {
    player.off('fullscreenchange', onFullscreenChange);
    restore();
  };
}

function togglePlayback(player: ReturnType<typeof videojs>) {
  if (player.paused()) player.play();
  else player.pause();
}

function toggleFullscreen(player: ReturnType<typeof videojs>) {
  if (player.isFullscreen()) player.exitFullscreen();
  else player.requestFullscreen();
}

function seekBy(player: ReturnType<typeof videojs>, seconds: number) {
  const time = (player.currentTime() ?? 0) + seconds;
  player.currentTime(seconds < 0 ? Math.max(0, time) : time);
}

function setupKeyboardShortcuts(player: ReturnType<typeof videojs>): (e: KeyboardEvent) => void {
  const actions: Record<string, () => void> = {
    ' ': () => togglePlayback(player),
    k: () => togglePlayback(player),
    ArrowLeft: () => seekBy(player, -5),
    ArrowRight: () => seekBy(player, 5),
    j: () => seekBy(player, -10),
    l: () => seekBy(player, 10),
    f: () => toggleFullscreen(player),
    m: () => player.muted(!player.muted()),
    ArrowUp: () => player.volume(clampVolume((player.volume() ?? 1) + 0.1)),
    ArrowDown: () => player.volume(clampVolume((player.volume() ?? 1) - 0.1)),
  };
  return (e: KeyboardEvent) => {
    if (player.isDisposed()) return;
    const tag = (e.target as HTMLElement)?.tagName;
    if (tag === 'INPUT' || tag === 'TEXTAREA') return;
    const action = Object.hasOwn(actions, e.key) ? actions[e.key] : undefined;
    if (!action) return;
    e.preventDefault();
    action();
  };
}

interface HeartbeatHandles {
  heartbeatInterval: ReturnType<typeof setInterval>;
  playbackInterval: ReturnType<typeof setInterval>;
  progressInterval: ReturnType<typeof setInterval>;
  handleVisibilityChange: () => void;
  handlePlay: () => void;
  handlePause: () => void;
  sendPlaybackExit: (exitType: string, preferBeacon?: boolean) => void;
}

function resolveResolution(player: ReturnType<typeof videojs>): string {
  const height = typeof player.videoHeight === 'function' ? player.videoHeight() : 0;
  return height ? `${height}p` : 'auto';
}

function setupHeartbeat(
  player: ReturnType<typeof videojs>,
  videoId: string,
  watchId: string,
  clientId: string,
  sessionId: string,
): HeartbeatHandles {
  let playbackSessionId: string | null = null;
  let totalPlayDurationMs = 0;
  let playStartedAt: number | null = null;
  let exitSent = false;

  const getCurrentTimeMs = () => Math.round((player.currentTime() ?? 0) * 1000);
  const getAccumulatedPlayDuration = () =>
    totalPlayDurationMs + (playStartedAt === null ? 0 : Date.now() - playStartedAt);

  const handlePlay = () => {
    if (playStartedAt === null && !exitSent) {
      playStartedAt = Date.now();
    }
  };

  const handlePause = () => {
    if (playStartedAt !== null) {
      totalPlayDurationMs += Date.now() - playStartedAt;
      playStartedAt = null;
    }
  };

  const heartbeatInterval = setInterval(() => {
    if (player.isDisposed()) return;
    api.post('/heartbeat/add', {
      videoId,
      playerTime: Math.floor(player.currentTime() ?? 0),
      playerStatus: player.paused() ? 'PAUSED' : 'PLAYING',
      clientId, sessionId,
    }).catch(() => {});
  }, 15000);

  api.post('/playback/start', { watchId, videoId, clientId, sessionId })
    .then((res) => {
      playbackSessionId = res.data?.data?.playbackSessionId ?? null;
      if (!player.paused()) {
        handlePlay();
      }
    })
    .catch(() => {});

  const playbackInterval = setInterval(() => {
    if (player.isDisposed() || !playbackSessionId) return;
    api.post('/playback/heartbeat', {
      playbackSessionId,
      currentTimeMs: getCurrentTimeMs(),
      isPlaying: !player.paused(),
      resolution: resolveResolution(player),
      totalPlayDurationMs: getAccumulatedPlayDuration(),
    }).catch(() => {});
  }, 15000);

  const sendPlaybackExit = (exitType: string, preferBeacon = false) => {
    if (exitSent || !playbackSessionId) return;
    handlePause();
    exitSent = true;

    const payload = {
      playbackSessionId,
      currentTimeMs: getCurrentTimeMs(),
      totalPlayDurationMs: getAccumulatedPlayDuration(),
      exitType,
      resolution: resolveResolution(player),
    };

    if (preferBeacon && typeof navigator.sendBeacon === 'function') {
      const data = JSON.stringify(payload);
      navigator.sendBeacon('/playback/exit', new Blob([data], { type: 'application/json' }));
      return;
    }

    api.post('/playback/exit', payload).catch(() => {});
  };

  const handleVisibilityChange = () => {
    if (document.visibilityState === 'hidden') {
      sendPlaybackExit('CLOSE_TAB', true);
    }
  };
  document.addEventListener('visibilitychange', handleVisibilityChange);
  player.on('play', handlePlay);
  player.on('playing', handlePlay);
  player.on('pause', handlePause);

  const progressInterval = setInterval(() => {
    if (player.isDisposed()) return;
    const time = player.currentTime() ?? 0;
    if (time > 0) {
      localStorage.setItem(`video_progress_${videoId}`, String(Math.floor(time)));
    }
  }, 5000);

  return {
    heartbeatInterval,
    playbackInterval,
    progressInterval,
    handleVisibilityChange,
    handlePlay,
    handlePause,
    sendPlaybackExit,
  };
}

export default function VideoPlayer({ src, poster, seekTime, videoId, watchId }: VideoPlayerProps) {
  const videoRef = useRef<HTMLDivElement>(null);
  const playerRef = useRef<ReturnType<typeof videojs> | null>(null);

  useEffect(() => {
    if (!videoRef.current) return;

    const player = initializePlayer(videoRef.current, src, seekTime, poster);
    playerRef.current = player;
    const cleanupFullscreen = setupFullscreen(player);

    const clientId = getClientId();
    const sessionId = getSessionId();
    const heartbeat = setupHeartbeat(player, videoId, watchId, clientId, sessionId);
    const handleKeydown = setupKeyboardShortcuts(player);
    document.addEventListener('keydown', handleKeydown);

    return () => {
      cleanupFullscreen?.();
      clearInterval(heartbeat.heartbeatInterval);
      clearInterval(heartbeat.playbackInterval);
      clearInterval(heartbeat.progressInterval);
      document.removeEventListener('keydown', handleKeydown);
      document.removeEventListener('visibilitychange', heartbeat.handleVisibilityChange);
      player.off('play', heartbeat.handlePlay);
      player.off('playing', heartbeat.handlePlay);
      player.off('pause', heartbeat.handlePause);
      heartbeat.sendPlaybackExit('NAVIGATE_AWAY');
      if (playerRef.current && !playerRef.current.isDisposed()) {
        playerRef.current.dispose();
        playerRef.current = null;
      }
    };
  }, [src, poster, seekTime, videoId, watchId]);

  return <div ref={videoRef} data-vjs-player />;
}
