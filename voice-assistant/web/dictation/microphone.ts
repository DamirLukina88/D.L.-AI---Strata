/**
 * Opens the microphone.
 *
 * On Linux, many people clean up their microphone with Easy Effects (https://github.com/wwmm/easyeffects). It appears
 * as a second microphone called "Easy Effects Source". When it is there we prefer it, and switch off the browser's own
 * clean-up: cleaning the same sound twice makes a voice harder to understand, not easier.
 */

/** The name of Easy Effects' microphone, in any spelling. */
const EASY_EFFECTS = /easy\s*effects\s*source/i;

/** What the browser should do to the sound: one channel, 16,000 samples per second. */
const SHAPE = { channelCount: 1, sampleRate: 16_000 };

/** Opens a microphone. `chosen` is the id from the settings; without one, we pick the best ourselves. */
export async function openMicrophone(chosen = ''): Promise<MediaStream> {
  const best = chosen || (await findEasyEffects());
  if (best) {
    // If it was unplugged since, we fall through to the default microphone. But a "no" of the user counts for all.
    const stream = await open(best).catch((error: Error) => {
      if (error.name === 'NotAllowedError') throw error;
      return null;
    });
    if (stream) return stream;
  }

  const standard = await open('');
  if (best) return standard;

  // Browsers hide the names of microphones until the first one has been allowed. So the search above finds nothing on
  // the very first visit, and we look once more now that we may see the names.
  const easyEffects = await findEasyEffects();
  const better = easyEffects ? await open(easyEffects).catch(() => null) : null;
  if (!better) return standard;
  closeMicrophone(standard);
  return better;
}

/** Closes a microphone, so that the browser's recording sign goes away. */
export function closeMicrophone(stream: MediaStream | null): void {
  stream?.getTracks().forEach((track) => track.stop());
}

/** All microphones, for the settings. The names are empty until the user has allowed the microphone once. */
export async function listMicrophones(): Promise<MediaDeviceInfo[]> {
  const devices = await navigator.mediaDevices.enumerateDevices();
  return devices.filter((device) => device.kind === 'audioinput' && device.deviceId);
}

async function findEasyEffects(): Promise<string> {
  const microphones = await listMicrophones().catch(() => []);
  return microphones.find(isEasyEffects)?.deviceId ?? '';
}

function isEasyEffects(device: MediaDeviceInfo): boolean {
  return EASY_EFFECTS.test(device.label);
}

/** Opens one microphone, or the default one when the id is empty. */
async function open(deviceId: string): Promise<MediaStream> {
  const microphones = await listMicrophones().catch(() => []);
  const alreadyClean = microphones.some((device) => device.deviceId === deviceId && isEasyEffects(device));
  return navigator.mediaDevices.getUserMedia({
    audio: {
      ...SHAPE,
      ...(deviceId ? { deviceId: { exact: deviceId } } : {}),
      echoCancellation: !alreadyClean,
      noiseSuppression: !alreadyClean,
      autoGainControl: !alreadyClean,
    },
  });
}
