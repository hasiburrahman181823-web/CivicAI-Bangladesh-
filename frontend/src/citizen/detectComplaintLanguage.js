import model from './complaint-language-model.json';

export function detectComplaintLanguage(text) {
  if (/[\u0985-\u09b9\u09ce\u09dc-\u09df]/.test(text)) return 'Bangla';
  const words = text.toLowerCase().trim().split(/\s+/u);
  const grams = new Set();
  for (const word of words) {
    const characters = Array.from(` ${word} `);
    for (let size = 2; size <= 4; size++) {
      for (let index = 0; index + size <= characters.length; index++) {
        grams.add(characters.slice(index, index + size).join(''));
      }
    }
  }
  let score = model.bias;
  for (const gram of grams) {
    if (Object.hasOwn(model.weights, gram)) score += model.weights[gram];
  }
  return score > 0 ? 'Banglish' : 'English';
}
