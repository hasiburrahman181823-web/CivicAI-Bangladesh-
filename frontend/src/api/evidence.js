const photoTypes = ['image/jpeg', 'image/png', 'image/webp'];
const videoTypes = ['video/mp4', 'video/quicktime', 'video/webm'];
const megabyte = 1024 * 1024;

export const photoAccept = [...photoTypes, '.jpg', '.jpeg', '.png', '.webp'].join(',');
export function validPhoto(file) {
  return (photoTypes.includes(file.type) || /\.(jpe?g|png|webp)$/i.test(file.name)) && file.size > 0 && file.size <= 2 * megabyte;
}

export const evidenceAccept = [...photoTypes, ...videoTypes, '.jpg', '.jpeg', '.png', '.webp', '.mp4', '.mov', '.webm'].join(',');

export function validEvidence(file) {
  const video = videoTypes.includes(file.type) || /\.(mp4|mov|webm)$/i.test(file.name);
  const photo = photoTypes.includes(file.type) || /\.(jpe?g|png|webp)$/i.test(file.name);
  return (video || photo) && file.size > 0 && file.size <= (video ? 12 : 2) * megabyte;
}

const categories = {
  bn: {Road: 'রাস্তা ও চলাচল', Water: 'পানি ও নিষ্কাশন', Waste: 'বর্জ্য ও পরিচ্ছন্নতা', Electricity: 'বিদ্যুৎ ও আলো'},
  en: {Road: 'Roads and access', Water: 'Water and drainage', Waste: 'Waste and cleanliness', Electricity: 'Electricity and lighting'},
};

export function evidenceFeedback(error, language) {
  const message = error.message;
  const bn = language === 'bn';
  const match = /^Evidence appears to show (Road|Water|Waste|Electricity)\./.exec(message);
  if (match) {
    const category = categories[language][match[1]];
    return bn ? `ফাইলটিতে “${category}” সংক্রান্ত সমস্যা দেখা যাচ্ছে। অভিযোগের ক্যাটাগরি ঠিক করুন, অথবা নির্বাচিত ক্যাটাগরির সঙ্গে মেলে এমন ফাইল দিন।`
      : `This file appears to show a “${category}” issue. Correct the complaint category or replace the file with matching evidence.`;
  }
  if (message.startsWith('Evidence does not show')) return bn
    ? 'ছবি বা ভিডিওতে অভিযোগের সঙ্গে সম্পর্কিত নাগরিক সমস্যা দেখা যাচ্ছে না। সমস্যাটি দেখা যায় এমন ফাইল দিন।'
    : 'This file does not appear to show a supported civic issue. Replace it with a photo or video showing the problem.';
  if (message.startsWith('Evidence does not clearly show') || message.startsWith('Could not read enough video frames')) return bn
    ? 'সমস্যাটি ছবিতে বা ভিডিওতে স্পষ্ট বোঝা যাচ্ছে না। নির্বাচিত ক্যাটাগরির সমস্যা পরিষ্কারভাবে দেখা যায় এমন ফাইল দিন।'
    : 'The selected issue is not clear in this file. Upload a clearer photo or clip showing the problem.';
  if (message.startsWith('Evidence checking is temporarily unavailable')) return bn
    ? 'এখন প্রমাণ যাচাই করা যাচ্ছে না। কিছুক্ষণ পর আবার চেষ্টা করুন।'
    : 'Evidence checking is temporarily unavailable. Try uploading again shortly.';
  if (message.startsWith('Evidence checking is busy')) return bn
    ? 'এখন অন্য প্রমাণ যাচাই হচ্ছে। কিছুক্ষণ পর আবার চেষ্টা করুন।'
    : 'Another file is being checked. Try again shortly.';
  if (message.startsWith('Evidence videos must be at most 30 seconds')) return bn
    ? 'ভিডিওটি ৩০ সেকেন্ডের মধ্যে ছোট করে আবার দিন।'
    : 'Trim the video to 30 seconds or less and upload it again.';
  if (message.startsWith('Only photos are accepted for new complaints')) return bn
    ? 'শুধু JPEG, PNG বা WebP ছবি দিন (সর্বোচ্চ ২ MB)।'
    : 'Only JPEG, PNG or WebP photos up to 2 MB are accepted.';
  if (error.status === 413 || /^(Upload a valid|Upload a playable)/.test(message)) return bn
    ? 'খোলা যায় এমন JPEG, PNG বা WebP ছবি (সর্বোচ্চ ২ MB), অথবা MP4, MOV বা WebM ভিডিও (সর্বোচ্চ ১২ MB) দিন।'
    : 'Use a readable JPEG, PNG or WebP image up to 2 MB, or an MP4, MOV or WebM video up to 12 MB.';
  return null;
}

export function complaintCategoryFeedback(error, language) {
  const match = /^Complaint text appears to describe (Road|Water|Waste|Electricity)\./.exec(error.message);
  if (!match) return null;
  const category = categories[language][match[1]];
  return language === 'bn' ? `বিবরণটি “${category}” সংক্রান্ত মনে হচ্ছে। ক্যাটাগরিটি বদলান অথবা নির্বাচিত ক্যাটাগরির সমস্যাটি বিবরণে লিখুন।`
    : `The description appears to be about “${category}”. Change the category or describe the selected issue.`;
}
