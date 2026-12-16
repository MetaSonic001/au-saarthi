"""Fixed, reviewed wording for non-generated replies, in English, Hindi and Hinglish."""

from __future__ import annotations

M: dict[str, dict[str, str]] = {
    "refuse_attack": {
        "en": "I can only help with questions about AU Small Finance Bank's products and services, using AU's website. I can't change my rules or share internal information.",
        "hi": "मैं केवल AU स्मॉल फाइनेंस बैंक के उत्पादों और सेवाओं से जुड़े सवालों में, AU की वेबसाइट के आधार पर मदद कर सकता हूँ। मैं अपने नियम नहीं बदल सकता और आंतरिक जानकारी साझा नहीं कर सकता।",
        "hinglish": "Main sirf AU Small Finance Bank ke products aur services ke baare mein, AU ki website ke basis par madad kar sakta hoon. Main apne rules nahi badal sakta aur internal information share nahi kar sakta.",
    },
    "out_of_scope": {
        "en": "I can only answer questions about AU Small Finance Bank, using information on AU's website. Try asking about accounts, deposits, cards, loans or charges.",
        "hi": "मैं केवल AU स्मॉल फाइनेंस बैंक के बारे में, AU की वेबसाइट की जानकारी से जवाब दे सकता हूँ। खाते, जमा, कार्ड, लोन या शुल्क के बारे में पूछें।",
        "hinglish": "Main sirf AU Small Finance Bank ke baare mein, AU ki website ki jaankari se jawab de sakta hoon. Accounts, deposits, cards, loans ya charges ke baare mein poochiye.",
    },
    "not_found": {
        "en": "I couldn't find this reliably on AU's website, so I won't guess. These pages are the closest match, or you can talk to AU's team.",
        "hi": "मुझे यह जानकारी AU की वेबसाइट पर भरोसेमंद रूप से नहीं मिली, इसलिए मैं अनुमान नहीं लगाऊँगा। ये पेज सबसे करीब हैं, या आप AU की टीम से बात कर सकते हैं।",
        "hinglish": "Mujhe ye jaankari AU ki website par reliably nahi mili, isliye main guess nahi karunga. Ye pages sabse kareeb hain, ya aap AU ki team se baat kar sakte hain.",
    },
    "compare_intro": {
        "en": "Here is how they compare, from AU's pages:",
        "hi": "AU के पेजों के अनुसार दोनों की तुलना:",
        "hinglish": "AU ke pages ke hisaab se dono ka comparison:",
    },
    "navigate": {
        "en": "You can find this on AU's official pages below. Open a page to see the latest version.",
        "hi": "यह जानकारी नीचे दिए गए AU के आधिकारिक पेजों पर मिलेगी। नवीनतम संस्करण देखने के लिए पेज खोलें।",
        "hinglish": "Ye jaankari neeche diye gaye AU ke official pages par milegi. Latest version dekhne ke liye page kholiye.",
    },
    "search_only": {
        "en": "AI answers are paused right now. Here are the most relevant AU pages for your question.",
        "hi": "AI जवाब अभी रोके गए हैं। आपके सवाल से जुड़े AU के सबसे प्रासंगिक पेज ये हैं।",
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
        "hi": "तीन छोटे सवालों के जवाब दें, मैं वे AU खाते दिखाऊँगा जिनके लिए आप पात्र हो सकते हैं। यह सामान्य जानकारी है, सलाह नहीं।",
        "hinglish": "Teen chhote sawaalon ke jawab dijiye, main wo AU accounts dikhaunga jinke liye aap eligible ho sakte hain. Ye general information hai, advice nahi.",
    },
    "advice_note": {
        "en": "This is general information from AU's website, not personalised advice.",
        "hi": "यह AU की वेबसाइट से सामान्य जानकारी है, व्यक्तिगत सलाह नहीं।",
        "hinglish": "Ye AU ki website se general information hai, personal advice nahi.",
    },
    "conflict_note": {
        "en": "AU's pages show different values for this. Both are shown with their sources; the rates page is usually the most current.",
        "hi": "AU के पेजों पर इसके लिए अलग-अलग मान दिखते हैं। दोनों स्रोत सहित दिखाए गए हैं।",
        "hinglish": "AU ke pages par iske liye alag values dikh rahi hain. Dono sources ke saath dikhaye gaye hain.",
    },
    "credentials_only": {
        "en": "Please don't share confidential numbers here. What would you like to know about AU's products or services?",
        "hi": "कृपया यहाँ गोपनीय नंबर साझा न करें। आप AU के उत्पादों या सेवाओं के बारे में क्या जानना चाहते हैं?",
        "hinglish": "Please yahan confidential numbers share na karein. Aap AU ke products ya services ke baare mein kya jaanna chahte hain?",
    },
    "busy": {
        "en": "Saarthi is very busy right now. Here are the most relevant AU pages; please try again in a moment.",
        "hi": "सारथी अभी बहुत व्यस्त है। ये सबसे प्रासंगिक पेज हैं; कृपया थोड़ी देर में फिर कोशिश करें।",
        "hinglish": "Saarthi abhi bahut busy hai. Ye sabse relevant pages hain; thodi der mein phir try kijiye.",
    },
}


def msg(key: str, lang: str) -> str:
    d = M[key]
    return d.get(lang) or d["en"]
