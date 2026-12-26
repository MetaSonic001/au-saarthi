import type { Lang } from "./types";

/** Hindi for the fixed sentences calculators send (titles, options, assumptions). Figures pass through untouched.
 * The server writes these from templates, so one pattern per template covers every amount. Unknown text is shown as sent. */
const HI: [RegExp, string][] = [
  [/^What (₹[\d,]+) a month can support$/, "$1 महीने पर कितना लोन"],
  [/^Plan for a (₹[\d,]+) purchase$/, "$1 की ख़रीद की योजना"],
  [/^Home loan: EMI for (₹[\d,]+)$/, "होम लोन: $1 की EMI"],
  [/^Personal loan: EMI for (₹[\d,]+)$/, "पर्सनल लोन: $1 की EMI"],
  [/^Vehicle loan: EMI for (₹[\d,]+)$/, "वाहन लोन: $1 की EMI"],
  [/^Two-wheeler loan: EMI for (₹[\d,]+)$/, "टू-व्हीलर लोन: $1 की EMI"],
  [/^Gold loan: EMI for (₹[\d,]+)$/, "गोल्ड लोन: $1 की EMI"],
  [/^Business loan: EMI for (₹[\d,]+)$/, "बिज़नेस लोन: $1 की EMI"],
  [/^Education loan: EMI for (₹[\d,]+)$/, "एजुकेशन लोन: $1 की EMI"],
  [/^Loan against property: EMI for (₹[\d,]+)$/, "संपत्ति पर लोन: $1 की EMI"],
  [/^Loan on ([\d.]+) g of gold$/, "$1 ग्राम सोने पर लोन"],
  [/^Study loan plan for (₹[\d,]+)$/, "$1 की पढ़ाई के लिए लोन योजना"],
  [/^(₹[\d,]+) a month for ([\d.]+) years$/, "$2 साल तक हर महीने $1"],
  [/^(Tax-Saver )?FD Maturity \(([^,]+), Regular\)$/, "FD मैच्योरिटी ($2)"],
  [/^(Tax-Saver )?FD Maturity \(([^,]+), Senior\)$/, "FD मैच्योरिटी ($2, वरिष्ठ नागरिक)"],
  [/^At ([\d.]+)% p\.a\.$/, "$1% सालाना पर"],
  [/^([\d.]+) years$/, "$1 साल"],
  [/^Loan (₹[\d,]+) for the same EMI$/, "उसी EMI में $1 का लोन"],
  [/^EMI (₹[\d,]+)\/month$/, "EMI $1/माह"],
  [/^EMI (₹[\d,]+)\/month · interest (₹[\d,]+)$/, "EMI $1/माह · कुल ब्याज $2"],
  [/^Assumes a (\d+)-year loan; a longer tenure lowers the EMI and raises the total interest\.$/, "$1 साल का लोन माना गया है; अवधि बढ़ाने से EMI घटती है और कुल ब्याज बढ़ता है।"],
  [/^Tenure kept to (\d+) years so the loan ends by age (\d+) \(assumption\)\.$/, "अवधि $1 साल रखी है ताकि लोन $2 साल की उम्र तक पूरा हो जाए (मान्यता)।"],
  [/^AU's published maximum for this loan is (₹[\d,]+), so the estimate stops there\.$/, "AU के अनुसार इस लोन की अधिकतम सीमा $1 है, इसलिए अनुमान वहीं तक है।"],
  [/^Worked out for ([\d.]+) years, the longest usual tenure for this loan, not the ([\d.]+) years asked for\.$/, "हिसाब $1 साल का है, जो इस लोन की सबसे लंबी आम अवधि है; माँगे गए $2 साल का नहीं।"],
  [/^AU lends at most (₹[\d,]+) on this loan, so these EMIs are for (₹[\d,]+), not the (₹[\d,]+) asked\.$/, "AU इस लोन पर अधिकतम $1 देता है, इसलिए ये EMI $2 की हैं, माँगे गए $3 की नहीं।"],
  [/^Price budget = loan \+ your savings of (₹[\d,]+)\.$/, "अनुमानित कीमत = लोन + आपकी $1 की बचत।"],
  [/^Price budget assumes you pay (\d+)% yourself\.$/, "अनुमानित कीमत में माना गया है कि $1% राशि आप देंगे।"],
  [/^Your present EMIs already use the share of income planned for loans\.$/, "आपकी मौजूदा EMI पहले से ही लोन के लिए रखी आय के हिस्से के बराबर है।"],
  [/^Keeps all EMIs within (\d+)% of take-home income \(upper limit (\d+)%\)\. This is a planning assumption, not AU's rule\.$/, "सभी EMI मासिक आय के $1% के अंदर रखी हैं (ऊपरी सीमा $2%)। यह योजना की मान्यता है, AU का नियम नहीं।"],
  [/^Income figure keeps EMIs within (\d+)% of take-home pay \(planning assumption, not AU's rule\)\.$/, "ज़रूरी आय में EMI को आय के $1% के अंदर रखा है (योजना की मान्यता, AU का नियम नहीं)।"],
  [/^Assumes you pay (\d+)% \((₹[\d,]+)\) yourself; tell me your own savings to change it\.$/, "माना गया है कि $1% ($2) आप देंगे; इसे बदलने के लिए अपनी बचत बताएँ।"],
  [/^All EMIs would take ([\d.]+)% of your monthly income; planning assumes up to (\d+)%\.$/, "सभी EMI आपकी मासिक आय का $1% लेंगी; योजना में $2% तक माना गया है।"],
  [/^Works back from the EMI you can pay\.$/, "आप जो EMI दे सकते हैं, उसी से उल्टा हिसाब लगाया गया है।"],
  [/^Processing fee, GST and insurance are not included\.$/, "प्रोसेसिंग फ़ीस, GST और बीमा शामिल नहीं हैं।"],
  [/^Uses ([\d.]+)% p\.a\.; your own rate is set when the loan is approved\.$/, "$1% सालाना दर ली गई है; आपकी दर लोन मंज़ूर होने पर तय होती है।"],
  [/^Uses ([\d.]+)% p\.a\., AU's average for this loan from (.+) \(range ([\d.]+)% to ([\d.]+)%\)\. Your own rate is set when the loan is approved\.$/, "$1% सालाना दर ली गई है: $2 में इस लोन पर AU की औसत दर (सीमा $3% से $4%)। आपकी दर लोन मंज़ूर होने पर तय होती है।"],
  [/^Uses the ([\d.]+)% rate you gave\.$/, "आपकी बताई $1% दर ली गई है।"],
  [/^Uses the gold price you gave\.$/, "सोने का आपका बताया भाव लिया गया है।"],
  [/^Only the net gold weight counts: .*$/, "सिर्फ़ शुद्ध सोने का वज़न गिना जाता है: नग और दूसरी धातु हटाई जाती है, और कम शुद्धता का मूल्य कम होता है।"],
  [/^Assumes the whole loan is taken at the start and EMIs begin (\d+) months after a ([\d.]+)-year course\.$/, "माना गया है कि पूरा लोन शुरू में लिया गया और EMI $2 साल के कोर्स के $1 महीने बाद शुरू होगी।"],
  [/^Uses the ([\d.]+)% yearly return you gave\. Market returns are not fixed and can be negative\.$/, "आपका बताया $1% सालाना रिटर्न लिया गया है। बाज़ार का रिटर्न तय नहीं होता और घट भी सकता है।"],
  [/^A planning estimate, not an approval\. .*$/, "यह योजना का अनुमान है, मंज़ूरी नहीं। आय, क्रेडिट इतिहास और दस्तावेज़ देखने के बाद राशि और दर AU तय करता है।"],
  [/^Mutual fund investments are subject to market risks\. .*$/, "म्यूचुअल फ़ंड निवेश बाज़ार जोखिमों के अधीन हैं। यह आपकी मान्यता पर गणना है, भविष्यवाणी या सलाह नहीं।"],
  [/^Illustration only, not financial or tax advice; .*$/, "सिर्फ़ उदाहरण के लिए, वित्तीय या कर सलाह नहीं; असली आँकड़े बुकिंग के समय AU Small Finance Bank के अनुसार होंगे।"],
];

export function calcText(text: string, lang: Lang): string {
  if (lang !== "hi" || !text) return text;
  for (const [re, hi] of HI) if (re.test(text)) return text.replace(re, hi);
  return text;
}
