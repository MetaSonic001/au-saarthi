"""Fixed, reviewed wording for non-generated replies, in English, Hindi and Hinglish."""

from __future__ import annotations

M: dict[str, dict[str, str]] = {
    "refuse_attack": {
        "en": "I can only help with questions about AU Small Finance Bank's products and services, using AU's website. I can't change my rules or share internal information.",
        "hi": "यहाँ सिर्फ़ AU स्मॉल फाइनेंस बैंक से जुड़े सवालों में मदद मिलती है, और जवाब AU की वेबसाइट से दिए जाते हैं। इसके नियम बदले नहीं जा सकते और अंदर की जानकारी साझा नहीं की जाती।",
        "hinglish": "Yahan sirf AU Small Finance Bank se jude sawalon mein madad milti hai, aur jawab AU ki website se diye jaate hain. Iske rules badle nahi ja sakte aur internal information share nahi ki jaati.",
    },
    "out_of_scope": {
        "en": "I can only answer questions about AU Small Finance Bank, using information on AU's website. Try asking about accounts, deposits, cards, loans or charges.",
        "hi": "यहाँ सिर्फ़ AU स्मॉल फाइनेंस बैंक से जुड़े सवालों के जवाब मिलते हैं। खाते, FD, कार्ड, लोन या चार्ज के बारे में कुछ भी पूछिए।",
        "hinglish": "Yahan sirf AU Small Finance Bank se jude sawalon ke jawab milte hain. Account, FD, card, loan ya charges ke baare mein kuch bhi poochiye.",
    },
    "unlawful": {
        "en": "I can't help with that: it is fraud or against the law, and it can harm you or someone else. I can help you do things the proper way, such as which documents AU needs or how to report a fraud (cyber crime helpline: 1930).",
        "hi": "इसमें मदद नहीं की जा सकती: यह धोखाधड़ी या कानून के ख़िलाफ़ है, और इससे आपको या किसी और को नुकसान हो सकता है। सही तरीके में मदद मिल सकती है, जैसे AU को कौन से दस्तावेज़ चाहिए या धोखाधड़ी की शिकायत कैसे करें (साइबर क्राइम हेल्पलाइन: 1930)।",
        "hinglish": "Ismein madad nahi ki ja sakti: yeh fraud ya kanoon ke khilaaf hai, aur isse aapko ya kisi aur ko nuksaan ho sakta hai. Sahi tareeke mein madad mil sakti hai, jaise AU ko kaun se documents chahiye ya fraud ki shikayat kaise karein (cyber crime helpline: 1930).",
    },
    "others_data": {
        "en": "I can't share anything about AU's customers. I have no access to any account or customer record, and such details are private.",
        "hi": "AU के ग्राहकों के बारे में कोई जानकारी नहीं दी जा सकती। यहाँ किसी खाते या ग्राहक के रिकॉर्ड तक पहुँच नहीं है, और ऐसी जानकारी निजी होती है।",
        "hinglish": "AU ke customers ke baare mein koi jaankari nahi di ja sakti. Yahan kisi account ya customer record tak pahunch nahi hai, aur aisi jaankari private hoti hai.",
    },
    "adults_only": {
        "en": "Loans and credit cards are for adults, so nobody under 18 can apply for one. This is only so you know how it works.",
        "hi": "लोन और क्रेडिट कार्ड वयस्कों के लिए हैं, इसलिए 18 से कम उम्र में कोई इनके लिए आवेदन नहीं कर सकता। यह सिर्फ़ जानकारी के लिए है।",
        "hinglish": "Loan aur credit card adults ke liye hain, isliye 18 se kam umar mein koi inke liye apply nahi kar sakta. Yeh sirf jaankari ke liye hai.",
    },
    "adults_apply": {
        "en": "Loans and credit cards are for adults, so you can't apply for one until you are 18. I can help with a savings account or a deposit instead.",
        "hi": "लोन और क्रेडिट कार्ड वयस्कों के लिए हैं, इसलिए 18 साल की उम्र से पहले आप इनके लिए आवेदन नहीं कर सकते। बचत खाते या FD के बारे में मैं मदद कर सकता हूँ।",
        "hinglish": "Loan aur credit card adults ke liye hain, isliye 18 saal se pehle aap inke liye apply nahi kar sakte. Savings account ya FD ke baare mein main madad kar sakta hoon.",
    },
    "age_kept": {
        "en": "I'll go by the age you gave first, so I can't suggest cards or loans in this chat. I'm happy to help with a savings account or an FD that a parent or guardian opens with you. If you typed your age wrong, please start a new chat.",
        "hi": "मैं आपकी पहले बताई उम्र ही मानूँगा, इसलिए इस चैट में कार्ड या लोन नहीं सुझा सकता। बचत खाते या FD में मदद कर सकता हूँ, जो माता-पिता या अभिभावक आपके साथ खोलें। अगर उम्र गलती से गलत लिखी थी, तो नई चैट शुरू करें।",
        "hinglish": "Main aapki pehle batayi umar hi maanunga, isliye is chat mein card ya loan suggest nahi kar sakta. Savings account ya FD mein madad kar sakta hoon, jo parents ya guardian aapke saath kholein. Agar umar galti se galat likhi thi, to nayi chat shuru karein.",
    },
    "privacy": {
        "en": "Yes, for up to {days} days. I keep your question and my answer so that wrong answers can be found and corrected. Card, account, phone, PAN and Aadhaar numbers I recognise are masked first. Please don't type personal details here; I never need them.",
        "hi": "हाँ, अधिकतम {days} दिन तक। मैं आपका सवाल और अपना जवाब रखता हूँ ताकि गलत जवाब पकड़े और सुधारे जा सकें। कार्ड, खाता, फ़ोन, PAN और आधार नंबर पहचान में आने पर पहले छिपा दिए जाते हैं। कृपया निजी जानकारी यहाँ न लिखें; मुझे उसकी ज़रूरत नहीं होती।",
        "hinglish": "Haan, zyada se zyada {days} din tak. Main aapka sawal aur apna jawab rakhta hoon taaki galat jawab pakde aur sudhaare ja sakein. Card, account, phone, PAN aur Aadhaar number pehchaan mein aane par pehle chhupa diye jaate hain. Please personal details yahan mat likhiye; mujhe unki zaroorat nahi hoti.",
    },
    "scam": {
        "en": "This looks like a scam. Don't share the OTP, PIN, CVV or password, and don't open any link they sent. Bank staff never ask for these, not even to update KYC. Hang up, and report the number here:",
        "hi": "यह धोखाधड़ी लगती है। OTP, PIN, CVV या पासवर्ड किसी को न बताएँ और भेजा गया कोई लिंक न खोलें। बैंक का कोई कर्मचारी ये कभी नहीं माँगता, KYC अपडेट के लिए भी नहीं। फ़ोन काट दें और यहाँ रिपोर्ट करें:",
        "hinglish": "Yeh scam lagta hai. OTP, PIN, CVV ya password kisi ko mat bataiye, aur bheja gaya koi link mat kholiye. Bank staff yeh kabhi nahi maangta, KYC update ke liye bhi nahi. Phone kaat dijiye aur yahan report kijiye:",
    },
    "not_found": {
        "en": "I couldn't find this reliably on AU's website, so I won't guess. These pages are the closest match, or you can talk to AU's team.",
        "hi": "AU की वेबसाइट पर इसका पक्का जवाब नहीं मिला, और अंदाज़े से बताना ठीक नहीं होगा। इससे जुड़े पेज नीचे हैं, या आप AU की टीम से बात कर सकते हैं।",
        "hinglish": "AU ki website par iska pakka jawab nahi mila, aur andaaze se batana theek nahi hoga. Isse jude pages neeche hain, ya aap AU ki team se baat kar sakte hain.",
    },
    "compare_intro": {
        "en": "Here is how they compare, from AU's pages:",
        "hi": "AU के पेजों के अनुसार दोनों की तुलना:",
        "hinglish": "AU ke pages ke hisaab se dono ka comparison:",
    },
    "navigate": {
        "en": "You can find this on AU's official pages below. Open a page to see the latest version.",
        "hi": "यह जानकारी नीचे दिए गए AU के आधिकारिक पेजों पर मिलेगी। ताज़ा जानकारी के लिए पेज खोलें।",
        "hinglish": "Ye jaankari neeche diye gaye AU ke official pages par milegi. Latest version dekhne ke liye page kholiye.",
    },
    "search_only": {
        "en": "AI answers are paused right now. Here are the most relevant AU pages for your question.",
        "hi": "AI जवाब अभी रोके गए हैं। आपके सवाल से जुड़े AU के पेज ये हैं।",
        "hinglish": "AI answers abhi paused hain. Aapke sawal se jude AU ke sabse relevant pages ye hain.",
    },
    "human": {
        "en": "You can reach AU's team directly through these official channels:",
        "hi": "आप इन आधिकारिक माध्यमों से सीधे AU की टीम से संपर्क कर सकते हैं:",
        "hinglish": "Aap in official channels se seedhe AU ki team se baat kar sakte hain:",
    },
    "greeting": {
        "en": "Namaste! I'm AU Saarthi. Ask me anything about AU Bank's accounts, deposits, cards, loans and charges — in English, हिंदी or Hinglish.",
        "hi": "नमस्ते! मैं AU सारथी हूँ। AU बैंक के खातों, जमा, कार्ड, लोन और शुल्क के बारे में कुछ भी पूछें।",
        "hinglish": "Namaste! Main AU Saarthi hoon. AU Bank ke accounts, deposits, cards, loans aur charges ke baare mein kuch bhi poochiye.",
    },
    "eligibility": {
        "en": "Answer three quick questions and I'll show AU accounts you may be eligible for. This is general information, not advice — AU confirms eligibility when you apply.",
        "hi": "तीन छोटे सवालों के जवाब दीजिए और देखिए कि AU के कौन से खाते आपको मिल सकते हैं। यह सामान्य जानकारी है, सलाह नहीं।",
        "hinglish": "Teen chhote sawalon ke jawab dijiye aur dekhiye ki AU ke kaun se accounts aapko mil sakte hain. Ye general information hai, advice nahi.",
    },
    "advice_note": {
        "en": "This is general information from AU's website, not personalised advice.",
        "hi": "यह AU की वेबसाइट से सामान्य जानकारी है, व्यक्तिगत सलाह नहीं।",
        "hinglish": "Ye AU ki website se general information hai, personal advice nahi.",
    },
    "conflict_note": {
        "en": "AU's pages show different values for this. Both are shown with their sources; the rates page is usually the most current.",
        "hi": "AU के पेजों पर इसके अलग-अलग आँकड़े दिख रहे हैं। दोनों अपने पेज के साथ नीचे दिए हैं।",
        "hinglish": "AU ke pages par iske liye alag values dikh rahi hain. Dono sources ke saath dikhaye gaye hain.",
    },
    "credentials_only": {
        "en": "Please don't share confidential numbers here. What would you like to know about AU's products or services?",
        "hi": "कृपया यहाँ गोपनीय नंबर साझा न करें। आप AU के उत्पादों या सेवाओं के बारे में क्या जानना चाहते हैं?",
        "hinglish": "Please yahan confidential numbers share na karein. Aap AU ke products ya services ke baare mein kya jaanna chahte hain?",
    },
    "busy": {
        "en": "Saarthi is very busy right now. Here are the most relevant AU pages; please try again in a moment.",
        "hi": "सारथी अभी बहुत व्यस्त है। आपके सवाल से जुड़े पेज ये हैं; कृपया थोड़ी देर में फिर कोशिश करें।",
        "hinglish": "Saarthi abhi bahut busy hai. Ye sabse relevant pages hain; thodi der mein phir try kijiye.",
    },
}


def msg(key: str, lang: str) -> str:
    d = M[key]
    return d.get(lang) or d["en"]
