import {
  computed,
  onBeforeUnmount,
  onMounted,
  ref,
  shallowRef,
  watch,
} from 'vue';

const URL_PATTERN = /https?:\/\/[^\s，。；！？、）)]+/gi;

export const toSpeechText = (content: string) => content.replace(URL_PATTERN, '').replace(/\s+/g, ' ')
  .trim();

export default function useVoicePreview(source: () => string) {
  const synth = typeof window !== 'undefined' && 'speechSynthesis' in window ? window.speechSynthesis : null;
  const voices = shallowRef<SpeechSynthesisVoice[]>([]);
  const speaking = ref(false);
  let current: SpeechSynthesisUtterance | null = null;

  const syncVoices = () => {
    voices.value = synth?.getVoices() || [];
  };
  const chineseVoice = computed(() => (
    voices.value.find(item => /^zh[-_]CN$/i.test(item.lang))
    || voices.value.find(item => /^zh/i.test(item.lang))
  ));
  const text = computed(() => toSpeechText(source()));
  const supported = computed(() => Boolean(synth && chineseVoice.value));

  const stop = () => {
    if (!current) {
      return;
    }
    current = null;
    speaking.value = false;
    synth?.cancel();
  };

  const toggle = () => {
    if (speaking.value) {
      stop();
      return;
    }
    if (!synth || !chineseVoice.value || !text.value) {
      return;
    }
    const utterance = new SpeechSynthesisUtterance(text.value);
    utterance.voice = chineseVoice.value;
    utterance.lang = chineseVoice.value.lang;
    const finish = () => {
      if (current === utterance) {
        current = null;
        speaking.value = false;
      }
    };
    utterance.onend = finish;
    utterance.onerror = finish;
    synth.cancel();
    current = utterance;
    speaking.value = true;
    synth.speak(utterance);
  };

  watch(source, stop);

  onMounted(() => {
    syncVoices();
    synth?.addEventListener('voiceschanged', syncVoices);
  });
  onBeforeUnmount(() => {
    stop();
    synth?.removeEventListener('voiceschanged', syncVoices);
  });

  return {
    speaking,
    supported,
    text,
    stop,
    toggle,
  };
}
