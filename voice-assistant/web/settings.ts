/**
 * The user's settings. They are kept in the browser, so they are still there after a restart.
 */
export interface Settings {
  // dictation
  /** "auto" or a language code. */
  language: string;
  /** Unusual words to expect, separated by spaces. */
  names: string;
  /** The id of a microphone, or empty for the best one. */
  microphone: string;
  stopOnSilence: boolean;
  sendAutomatically: boolean;

  // voice
  /** Whether a spoken question gets a spoken answer. */
  speakAnswers: boolean;
  /** Reply in English, whatever language the question is in. The voice can speak nothing else. */
  onlyEnglish: boolean;
  voice: string;
  speed: number;
  pitch: number;

  // Ray
  showRay: boolean;
}

const DEFAULTS: Settings = {
  language: 'auto',
  names: '',
  microphone: '',
  stopOnSilence: true,
  sendAutomatically: true,
  speakAnswers: true,
  onlyEnglish: true,
  voice: '',
  speed: 1.05, // a little livelier than the voice's own pace
  pitch: 1.5, // Ray is small, so his voice is higher than a grown-up's
  showRay: true,
};

const PLACE = 'voice-assistant-settings';

export function loadSettings(): Settings {
  try {
    return { ...DEFAULTS, ...JSON.parse(localStorage.getItem(PLACE) ?? '{}') };
  } catch {
    return { ...DEFAULTS }; // the stored text is damaged: begin again
  }
}

/**
 * Connects the settings with a form. A field belongs to the setting that has the same name. Changes are stored at
 * once, so there is no "save" button. `onChange` hears about each change.
 *
 * Only the field that was changed is stored. A list can be empty for a while: the browser hides the microphones until
 * the user has allowed one. Storing all fields would then forget which microphone was chosen. It would also undo what
 * the user has changed in another window meanwhile.
 */
export function connectForm(form: HTMLFormElement, settings: Settings, onChange: () => void): void {
  showSettings(form, settings);
  form.addEventListener('input', (event) => {
    const field = event.target as HTMLInputElement | HTMLSelectElement;
    const value = field instanceof HTMLInputElement && field.type === 'checkbox' ? field.checked
      : field.type === 'range' ? Number(field.value)
      : field.value;
    Object.assign(settings, { [field.name]: value });
    showNumbers(form);
    localStorage.setItem(PLACE, JSON.stringify({ ...loadSettings(), [field.name]: value }));
    onChange();
  });
}

/** Writes the settings into the form. Call it again after a list has got new choices. */
export function showSettings(form: HTMLFormElement, settings: Settings): void {
  for (const field of fieldsOf(form)) {
    const value = settings[field.name as keyof Settings];
    if (field instanceof HTMLInputElement && field.type === 'checkbox') field.checked = Boolean(value);
    else field.value = String(value);
  }
  showNumbers(form);
}

/** Shows the number beside each slider. */
function showNumbers(form: HTMLFormElement): void {
  for (const slider of form.querySelectorAll<HTMLInputElement>('input[type=range]')) {
    const number = form.querySelector(`output[for=${slider.id}]`);
    if (number) number.textContent = `${Number(slider.value).toFixed(2)}×`;
  }
}

function fieldsOf(form: HTMLFormElement): Array<HTMLInputElement | HTMLSelectElement> {
  return [...form.querySelectorAll<HTMLInputElement | HTMLSelectElement>('input[name], select[name]')];
}
