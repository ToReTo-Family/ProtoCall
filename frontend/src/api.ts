let csrf = '';
export function setCsrf(value: string) { csrf = value; }
export async function api<T = any>(path: string, method = 'GET', body?: unknown): Promise<T> {
  const form = body instanceof FormData;
  const response = await fetch('/api' + path, {method, credentials:'same-origin', headers: {
    ...(body && !form ? {'Content-Type':'application/json'} : {}),
    ...(method !== 'GET' ? {'X-CSRF-Token':csrf} : {})
  }, body: body ? form ? body : JSON.stringify(body) : undefined});
  if (!response.ok) {
    if (response.status === 401 && !path.startsWith('/auth/')) window.dispatchEvent(new Event('protocall-session-expired'));
    const error = await response.json().catch(() => ({detail:'Сервер недоступен. Повторите запрос.'}));
    throw new Error(typeof error.detail === 'string' ? error.detail : 'Проверьте заполнение полей');
  }
  return response.json();
}
export const date = (value: number) => new Date(value * 1000).toLocaleString('ru-RU');
export const timecode = (seconds: number) => new Date(seconds * 1000).toISOString().slice(11,19);
export const labels: Record<string,string> = {queued:'В очереди',pending:'В очереди',running:'Выполняется',processing:'Обработка',ready:'Готов к работе',succeeded:'Готово',failed:'Ошибка',cancelled:'Отменено',audio:'Подготовка аудио',asr:'Распознавание речи',diarization:'Разделение голосов',alignment:'Совмещение реплик',speaker_identification:'Определение спикеров',diarization_lm:'Уточнение говорящих',qwen:'Создание протокола',draft_ready:'Черновик готов',chat_answer:'Модель готовит ответ',preflight:'Проверка моделей',transcript_validation:'Проверка стенограммы',document_validation:'Сохранение черновика',pipeline:'Обработка записи',sample:'Голосовой образец',chat:'Ответ модели',export:'Экспорт Word',summarize:'Обновление протокола'};

Object.assign(labels,{interrupted:'Обработка прервана',superseded:'Запуск заменён повторным',report:'Сохранение отчёта',completed:'Завершено',started:'Начало обработки',llm:'Запрос к модели',baseline:'Исходная стенограмма',skipped:'Отключён',fallback:'Исходная разметка после ошибки',ok:'Завершён'});
