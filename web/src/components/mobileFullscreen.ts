import type FullscreenToggle from 'video.js/dist/types/control-bar/fullscreen-toggle';
import type SeekBar from 'video.js/dist/types/control-bar/progress-control/seek-bar';
import type Player from 'video.js/dist/types/player';

type LockableOrientation = ScreenOrientation & {
  lock?: (direction: 'landscape') => Promise<void>;
};

// Screen orientation is shared across player instances and source changes.
let owner: symbol | undefined;

function lockLandscape() {
  const orientation = screen.orientation as LockableOrientation | undefined;
  if (!orientation?.lock || !orientation.unlock) return;
  const token = Symbol();
  let cancelled = false;
  function release() {
    if (owner !== token) return;
    owner = undefined;
    try {
      orientation?.unlock();
    } catch {
      // The document may already have left fullscreen.
    }
  }
  try {
    orientation.lock('landscape').then(() => {
      if (cancelled && owner) return;
      owner = token;
      if (cancelled) release();
    }).catch(() => { /* CSS rotation follows the viewport independently. */ });
  } catch {
    return;
  }
  return () => {
    cancelled = true;
    release();
  };
}

function wantsLandscape(player: Player) {
  const width = player.videoWidth();
  const height = player.videoHeight();
  return !width || !height || width > height;
}

export function setupMobileFullscreen(
  player: Player, box: HTMLElement, wechat: boolean, updateZoom?: () => void,
) {
  let attempted = false;
  let cancelLock: (() => void) | undefined;
  function release() {
    attempted = false;
    cancelLock?.();
    cancelLock = undefined;
  }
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

    if (width > height) {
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
    if (!player.isFullscreen() || !wantsLandscape(player)) {
      release();
      return reset();
    }
    const size = rotationSize();
    if (!size) return reset();
    if (!attempted) {
      attempted = true;
      cancelLock = lockLandscape();
    }
    root.style.setProperty('--player-width', size.width + 'px');
    root.style.setProperty('--player-height', size.height + 'px');
    root.classList.add('vjs-rotated');
    if (seek) seek.calculateDistance = rotatedDistance;
  }

  // Video.js disables this button when browser fullscreen is unavailable.
  toggle?.enable();
  function syncWindow() {
    toggle?.handleFullscreenChange();
    updateZoom?.();
    sync();
  }
  const cleanupRequests = installRequests(player, box, wechat, syncWindow);
  player.on('enterFullWindow', syncWindow);
  player.on('exitFullWindow', syncWindow);
  player.on('fullscreenchange', sync);
  player.on('loadedmetadata', sync);
  window.addEventListener('resize', sync);
  viewport?.addEventListener?.('resize', sync);
  return () => {
    cleanupRequests();
    player.off('enterFullWindow', syncWindow);
    player.off('exitFullWindow', syncWindow);
    player.off('fullscreenchange', sync);
    player.off('loadedmetadata', sync);
    window.removeEventListener('resize', sync);
    viewport?.removeEventListener?.('resize', sync);
    release();
    reset();
  };
}

function installRequests(player: Player, box: HTMLElement, wechat: boolean, sync: () => void) {
  const { requestFullscreen, exitFullscreen } = player;
  let delegated = false;
  let native = false;
  let pending: symbol | undefined;

  // Video.js checks its own element on document changes. Restore the state
  // after its listener runs when the fullscreen element is our outer box.
  function onChange() {
    if (document.fullscreenElement === box && (pending || native)) {
      native = true;
      player.isFullscreen(true);
    } else if (native) {
      native = false;
      pending = undefined;
      player.isFullscreen(false);
    } else if (player.isFullWindow) {
      player.isFullscreen(true);
    } else return;
    sync();
  }

  async function leaveBox() {
    if (document.fullscreenElement !== box) return;
    try {
      await document.exitFullscreen();
    } catch {
      // Keep the controls in sync if the browser refused to exit.
    }
  }

  document.addEventListener('fullscreenchange', onChange);
  function canUseBox() {
    return !wechat || (/Android/i.test(navigator.userAgent) && document.fullscreenEnabled && wantsLandscape(player));
  }
  player.requestFullscreen = async () => {
    if (pending || native || player.isFullWindow) return;
    // Video.js can use a prefixed fullscreen API for known portrait clips.
    delegated = !wechat && !box.requestFullscreen && !wantsLandscape(player);
    if (delegated) {
      return requestFullscreen.call(player);
    }
    if (canUseBox() && box.requestFullscreen) {
      const token = Symbol();
      pending = token;
      try {
        await box.requestFullscreen();
      } catch {
        // Embedded browsers may expose the API but reject the request.
      }
      if (pending !== token) {
        if (!pending && !native) await leaveBox();
        return;
      }
      onChange();
      pending = undefined;
    }
    if (!native) player.enterFullWindow();
  };
  player.exitFullscreen = async () => {
    pending = undefined;
    if (player.isFullWindow) player.exitFullWindow();
    else if (native) {
      await leaveBox();
      if (native) onChange();
    } else if (delegated) return exitFullscreen.call(player);
  };
  return () => {
    document.removeEventListener('fullscreenchange', onChange);
    pending = undefined;
    if (player.isFullWindow) player.exitFullWindow();
    if (native) {
      native = false;
      void leaveBox();
    }
    player.requestFullscreen = requestFullscreen;
    player.exitFullscreen = exitFullscreen;
  };
}
