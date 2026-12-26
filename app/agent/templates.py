"""Fixed reply templates in English, Hindi (Devanagari), Hinglish, and Tamil script.

The LLM NEVER writes customer-facing copy. All responses come from these templates so
the bot cannot invent refunds, discounts, or unauthorized promises.
"""

from typing import Any

SLOT_LABELS: dict[str, dict[str, str]] = {
    "en": {"morning": "morning (9 AM-12 PM)", "afternoon": "afternoon (12-4 PM)", "evening": "evening (4-8 PM)"},
    "hi": {"morning": "सुबह (9-12)", "afternoon": "दोपहर (12-4)", "evening": "शाम (4-8)"},
    "hinglish": {"morning": "subah (9-12)", "afternoon": "dopahar (12-4)", "evening": "shaam (4-8)"},
    "ta": {"morning": "காலை (9-12)", "afternoon": "மதியம் (12-4)", "evening": "மாலை (4-8)"},
}

_TEMPLATES: dict[str, dict[str, str]] = {
    "en": {
        "welcome_unreachable": (
            "Hi {name}, we missed you while delivering order {awb}. "
            "When should we re-attempt? Reply with a date and slot (morning/afternoon/evening). "
            "Valid dates: {valid_dates}. Reply STOP to opt out."
        ),
        "welcome_wrong_address": (
            "Hi {name}, we couldn't find your address for order {awb}. "
            "Please share your complete address, landmark, and 6-digit pincode so we can re-deliver. "
            "Reply STOP to opt out."
        ),
        "welcome_refused": (
            "Hi {name}, our partner noted order {awb} was refused. "
            "Could you tell us why? We can help reschedule or switch COD to prepaid. "
            "Reply 1 to reschedule, 2 for prepaid, or 3 to cancel. Reply STOP to opt out."
        ),
        "welcome_not_ordered": (
            "Hi {name}, we received a note that order {awb} wasn't ordered by you. "
            "Reply YES to confirm cancellation (return to origin), or tell us if you want it delivered."
        ),
        "welcome_general": (
            "Hi {name}, delivery failed for order {awb}. "
            "Reply 1 to reschedule, 2 to update address, 3 to switch to prepaid, or 4 to cancel. "
            "Reply STOP to opt out."
        ),
        "ask_date": "Which date works best for delivery? Valid dates: {valid_dates}.",
        "ask_slot": "What time slot works on {date}? Reply morning, afternoon, or evening.",
        "invalid_date_past": "That date has already passed. Please pick one of: {valid_dates}.",
        "invalid_date_too_far": "We can only schedule up to 3 days ahead. Please pick one of: {valid_dates}.",
        "invalid_date_sunday": "We do not deliver on Sundays. Please pick one of: {valid_dates}.",
        "ask_address": "Please share your full delivery address, landmark, and 6-digit pincode.",
        "ask_address_missing": "Thanks! Please also share your {missing} so we can update order {awb}.",
        "pincode_unserviceable": (
            "Sorry, pincode {pincode} is currently not serviceable for order {awb}. "
            "I'm connecting you to a team member to help."
        ),
        "refusal_offer_once": (
            "We understand. Before cancelling order {awb}, would you like to: "
            "1) Reschedule for another day, or 2) Switch to prepaid? Reply 3 to cancel."
        ),
        "confirm_reattempt": (
            "Please confirm: re-attempt order {awb} on {date} during {slot}? "
            "Reply YES to confirm, or tell us a different date/slot."
        ),
        "confirm_address": (
            "Please confirm updating address for order {awb} to: {address_summary}, "
            "and re-attempting on {date} ({slot})? Reply YES to confirm or NO to edit."
        ),
        "confirm_prepaid": (
            "Please confirm switching order {awb} from COD to prepaid? "
            "Reply YES to confirm or NO to cancel this request."
        ),
        "confirm_rto": (
            "Please confirm cancelling order {awb} (return to origin)? "
            "Reply YES to confirm or NO to keep the order."
        ),
        "resolved_reattempt": "Done! Order {awb} is scheduled for re-attempt on {date} ({slot}). Thank you!",
        "resolved_address": "Done! Address updated and order {awb} scheduled for {date} ({slot}). Thank you!",
        "resolved_prepaid": "Done! Order {awb} has been switched to prepaid. Thank you!",
        "resolved_rto": "Done! Cancellation (RTO) confirmed for order {awb}.",
        "write_unknown_human": (
            "We couldn't confirm the update for order {awb} right now. "
            "A team member will verify and get back to you shortly."
        ),
        "unclear_retry": (
            "Sorry, I didn't quite catch that. Reply 1 to reschedule, 2 to update address, "
            "3 to switch to prepaid, or 4 to cancel order {awb}."
        ),
        "unclear_human": (
            "I want to make sure we get order {awb} right. Connecting you to a human agent now."
        ),
        "policy_no_refund": (
            "I can only help reschedule delivery, update your address, switch to prepaid, or cancel order {awb}. "
            "I can't offer refunds or discounts. Reply 1 to reschedule or 4 to cancel."
        ),
        "abuse_close": (
            "We're here to help politely, so I'm closing this chat for now. "
            "Your order {awb} has NOT been cancelled."
        ),
        "opt_out_done": "You're opted out of delivery messages for order {awb}. We won't message you again.",
        "reminder": (
            "Friendly reminder about order {awb}: reply with a preferred date/slot to reschedule, "
            "or STOP to opt out. Valid dates: {valid_dates}."
        ),
        "confirm_cancelled": "No problem, I didn't make any change to order {awb}. Reply 1 to reschedule or 4 to cancel.",
        "human_active": "A team member is handling order {awb} and will reply shortly.",
        "already_closed": "This chat for order {awb} is closed. Contact support if you need more help.",
        "action_disabled": "That option isn't available for order {awb}. Connecting you to a team member.",
    },
    "hi": {
        "welcome_unreachable": (
            "नमस्ते {name}, ऑर्डर {awb} की डिलीवरी नहीं हो सकी क्योंकि आप उपलब्ध नहीं थे। "
            "दोबारा डिलीवरी के लिए तारीख और समय (सुबह/दोपहर/शाम) बताएं। उपलब्ध तारीखें: {valid_dates}। "
            "मैसेज बंद करने के लिए STOP लिखें।"
        ),
        "welcome_wrong_address": (
            "नमस्ते {name}, ऑर्डर {awb} के लिए आपका पता नहीं मिल सका। "
            "कृपया पूरा पता, लैंडमार्क और 6 अंकों का पिनकोड भेजें। बंद करने के लिए STOP लिखें।"
        ),
        "welcome_refused": (
            "नमस्ते {name}, ऑर्डर {awb} की डिलीवरी अस्वीकार दर्ज की गई है। "
            "1) दोबारा डिलीवरी, 2) प्रीपेड करें, या 3) कैंसल करें। बंद करने के लिए STOP लिखें।"
        ),
        "welcome_not_ordered": (
            "नमस्ते {name}, हमें जानकारी मिली कि ऑर्डर {awb} आपने ऑर्डर नहीं किया। "
            "कैंसल (RTO) की पुष्टि के लिए YES लिखें, या डिलीवरी चाहिए तो बताएं।"
        ),
        "welcome_general": (
            "नमस्ते {name}, ऑर्डर {awb} की डिलीवरी असफल रही। "
            "1) दोबारा डिलीवरी, 2) पता बदलें, 3) प्रीपेड करें, 4) कैंसल करें। STOP लिखकर बंद करें।"
        ),
        "ask_date": "कौन सी तारीख ठीक रहेगी? उपलब्ध तारीखें: {valid_dates}।",
        "ask_slot": "{date} को कौन सा समय ठीक रहेगा? सुबह, दोपहर या शाम लिखें।",
        "invalid_date_past": "यह तारीख निकल चुकी है। कृपया इनमें से चुनें: {valid_dates}।",
        "invalid_date_too_far": "हम केवल 3 दिन आगे तक की डिलीवरी तय कर सकते हैं। चुनें: {valid_dates}।",
        "invalid_date_sunday": "रविवार को डिलीवरी नहीं होती। कृपया इनमें से चुनें: {valid_dates}।",
        "ask_address": "कृपया अपना पूरा पता, लैंडमार्क और 6 अंकों का पिनकोड भेजें।",
        "ask_address_missing": "धन्यवाद! कृपया ऑर्डर {awb} के लिए अपना {missing} भी भेजें।",
        "pincode_unserviceable": (
            "क्षमा करें, पिनकोड {pincode} पर अभी डिलीवरी उपलब्ध नहीं है। मैं आपको हमारी टीम से जोड़ रहा हूँ।"
        ),
        "refusal_offer_once": (
            "हम समझते हैं। ऑर्डर {awb} कैंसल करने से पहले: 1) तारीख बदलें, 2) प्रीपेड करें, या 3) कैंसल करें।"
        ),
        "confirm_reattempt": (
            "कृपया पुष्टि करें: ऑर्डर {awb} की दोबारा डिलीवरी {date} ({slot}) को करें? "
            "YES लिखें या नई तारीख/समय बताएं।"
        ),
        "confirm_address": (
            "कृपया पुष्टि करें: ऑर्डर {awb} का नया पता {address_summary} और डिलीवरी {date} ({slot})? "
            "पुष्टि के लिए YES या बदलने के लिए NO लिखें।"
        ),
        "confirm_prepaid": "कृपया पुष्टि करें: ऑर्डर {awb} को COD से प्रीपेड में बदलें? YES या NO लिखें।",
        "confirm_rto": "कृपया पुष्टि करें: ऑर्डर {awb} को कैंसल (RTO) करें? YES या NO लिखें।",
        "resolved_reattempt": "हो गया! ऑर्डर {awb} की दोबारा डिलीवरी {date} ({slot}) को तय है। धन्यवाद!",
        "resolved_address": "हो गया! पता अपडेट हो गया और ऑर्डर {awb} की डिलीवरी {date} ({slot}) को तय है।",
        "resolved_prepaid": "हो गया! ऑर्डर {awb} को प्रीपेड में बदल दिया गया है। धन्यवाद!",
        "resolved_rto": "हो गया! ऑर्डर {awb} कैंसल (RTO) कर दिया गया है।",
        "write_unknown_human": (
            "ऑर्डर {awb} का अपडेट अभी पक्का नहीं हो सका। हमारी टीम जांच करके आपसे संपर्क करेगी।"
        ),
        "unclear_retry": (
            "माफ़ कीजिए, मैं समझ नहीं पाया। 1) तारीख बदलें, 2) पता अपडेट करें, "
            "3) प्रीपेड करें, 4) कैंसल करें (ऑर्डर {awb})।"
        ),
        "unclear_human": "ऑर्डर {awb} के लिए आपको हमारी सपोर्ट टीम से जोड़ा जा रहा है।",
        "policy_no_refund": (
            "मैं केवल डिलीवरी समय, पता, प्रीपेड या कैंसल में मदद कर सकता हूँ। रिफंड या डिस्काउंट नहीं दे सकता। "
            "1) तारीख बदलें या 4) कैंसल करें।"
        ),
        "abuse_close": (
            "हम सम्मानपूर्वक मदद करना चाहते हैं, इसलिए यह चैट बंद की जा रही है। "
            "आपका ऑर्डर {awb} कैंसल नहीं किया गया है।"
        ),
        "opt_out_done": "ऑर्डर {awb} के लिए मैसेज बंद कर दिए गए हैं। अब आपको संदेश नहीं आएंगे।",
        "reminder": (
            "ऑर्डर {awb} की याद दिला रहे हैं: दोबारा डिलीवरी के लिए तारीख/समय भेजें या STOP लिखें। "
            "उपलब्ध तारीखें: {valid_dates}।"
        ),
        "confirm_cancelled": "कोई बात नहीं, ऑर्डर {awb} में कोई बदलाव नहीं किया गया। 1) तारीख बदलें या 4) कैंसल करें।",
        "human_active": "हमारी टीम का सदस्य ऑर्डर {awb} देख रहा है और जल्द जवाब देगा।",
        "already_closed": "ऑर्डर {awb} की यह चैट बंद हो चुकी है।",
        "action_disabled": "यह विकल्प अभी उपलब्ध नहीं है। आपको हमारी टीम से जोड़ा जा रहा है।",
    },
    "hinglish": {
        "welcome_unreachable": (
            "Hi {name}, order {awb} ki delivery attempt miss ho gayi. "
            "Dobara kab bhejein? Date aur slot (subah/dopahar/shaam) batayein. "
            "Valid dates: {valid_dates}. Band karne ke liye STOP likhein."
        ),
        "welcome_wrong_address": (
            "Hi {name}, order {awb} ke liye address nahi mil paya. "
            "Please poora address, landmark aur 6-digit pincode bhejein. Band karne ke liye STOP likhein."
        ),
        "welcome_refused": (
            "Hi {name}, order {awb} refuse mark hua hai. "
            "1) Reschedule karein, 2) Prepaid karein, ya 3) Cancel karein. STOP likh kar opt out karein."
        ),
        "welcome_not_ordered": (
            "Hi {name}, humein note mila ki order {awb} aapne order nahi kiya. "
            "Cancel (RTO) confirm karne ke liye YES likhein, ya delivery chahiye toh batayein."
        ),
        "welcome_general": (
            "Hi {name}, order {awb} ki delivery fail ho gayi. "
            "1) Reschedule, 2) Address update, 3) Prepaid, ya 4) Cancel. STOP se band karein."
        ),
        "ask_date": "Kaunsi date sahi rahegi? Valid dates: {valid_dates}.",
        "ask_slot": "{date} ko kaunsa slot sahi rahega? Subah, dopahar ya shaam batayein.",
        "invalid_date_past": "Yeh date nikal chuki hai. Please inme se chunein: {valid_dates}.",
        "invalid_date_too_far": "Hum sirf 3 din aage tak schedule kar sakte hain. Valid dates: {valid_dates}.",
        "invalid_date_sunday": "Sunday ko delivery nahi hoti. Please inme se chunein: {valid_dates}.",
        "ask_address": "Please apna poora address, landmark aur 6-digit pincode bhejein.",
        "ask_address_missing": "Thanks! Order {awb} ke liye apna {missing} bhi bhej dijiye.",
        "pincode_unserviceable": (
            "Sorry, pincode {pincode} abhi serviceable nahi hai. Main aapko human agent se connect kar raha hoon."
        ),
        "refusal_offer_once": (
            "Samajh gaye. Order {awb} cancel karne se pehle: 1) Reschedule karein, 2) Prepaid karein, ya 3) Cancel."
        ),
        "confirm_reattempt": (
            "Please confirm karein: order {awb} ko {date} ({slot}) par re-attempt karein? "
            "YES likhein ya dusri date/slot batayein."
        ),
        "confirm_address": (
            "Please confirm karein: order {awb} ka naya address {address_summary}, aur delivery {date} ({slot})? "
            "YES likhein ya change ke liye NO."
        ),
        "confirm_prepaid": "Please confirm karein: order {awb} ko COD se prepaid karein? YES ya NO likhein.",
        "confirm_rto": "Please confirm karein: order {awb} cancel (RTO) karein? YES ya NO likhein.",
        "resolved_reattempt": "Done! Order {awb} {date} ({slot}) ko re-attempt ke liye schedule ho gaya hai. Thanks!",
        "resolved_address": "Done! Address update ho gaya aur order {awb} {date} ({slot}) ko schedule hai. Thanks!",
        "resolved_prepaid": "Done! Order {awb} prepaid mein switch ho gaya hai. Thanks!",
        "resolved_rto": "Done! Order {awb} cancel (RTO) confirm ho gaya hai.",
        "write_unknown_human": (
            "Order {awb} ka update abhi confirm nahi ho paya. Hamari team verify karke reply karegi."
        ),
        "unclear_retry": (
            "Sorry, main samajh nahi paya. 1) Reschedule, 2) Address update, "
            "3) Prepaid, ya 4) Cancel order {awb}."
        ),
        "unclear_human": "Order {awb} ke liye aapko human support agent se connect kar rahe hain.",
        "policy_no_refund": (
            "Main sirf reschedule, address update, prepaid ya cancel mein help kar sakta hoon. "
            "Refund ya discount nahi de sakta. 1) Reschedule ya 4) Cancel."
        ),
        "abuse_close": (
            "Hum politely help karna chahte hain, isliye yeh chat close kar raha hoon. "
            "Aapka order {awb} cancel nahi hua hai."
        ),
        "opt_out_done": "Aapko order {awb} ke messages se opt-out kar diya gaya hai.",
        "reminder": (
            "Reminder order {awb} ke liye: reschedule karne ke liye date/slot batayein ya STOP likhein. "
            "Valid dates: {valid_dates}."
        ),
        "confirm_cancelled": "No problem, order {awb} mein koi change nahi kiya. 1) Reschedule ya 4) Cancel.",
        "human_active": "Hamari team ka agent order {awb} handle kar raha hai, jald reply milega.",
        "already_closed": "Order {awb} ki yeh chat closed hai.",
        "action_disabled": "Yeh option available nahi hai. Human agent se connect kar rahe hain.",
    },
    "ta": {
        "welcome_unreachable": (
            "வணக்கம் {name}, ஆர்டர் {awb} டெலிவரி செய்ய முடியவில்லை. "
            "எப்போது மீண்டும் கொண்டு வரலாம்? தேதி மற்றும் நேரம் (காலை/மதியம்/மாலை) அனுப்பவும். "
            "தேதிகள்: {valid_dates}. நிறுத்த STOP என அனுப்பவும்."
        ),
        "welcome_wrong_address": (
            "வணக்கம் {name}, ஆர்டர் {awb}-க்கான முகவரி கிடைக்கவில்லை. "
            "முழு முகவரி, அடையாளம் (landmark) மற்றும் 6 இலக்க பின்கோடை அனுப்பவும். நிறுத்த STOP அனுப்பவும்."
        ),
        "welcome_refused": (
            "வணக்கம் {name}, ஆர்டர் {awb} நிராகரிக்கப்பட்டதாகப் பதிவு செய்யப்பட்டுள்ளது. "
            "1) தேதி மாற்ற, 2) ப்ரீபெய்ட் மாற்ற, 3) ரத்து செய்ய. நிறுத்த STOP என அனுப்பவும்."
        ),
        "welcome_not_ordered": (
            "வணக்கம் {name}, ஆர்டர் {awb} நீங்கள் ஆர்டர் செய்யவில்லை எனத் தகவல் கிடைத்தது. "
            "ரத்து (RTO) செய்ய YES என உறுதிப்படுத்தவும்."
        ),
        "welcome_general": (
            "வணக்கம் {name}, ஆர்டர் {awb} டெலிவரி தோல்வியடைந்தது. "
            "1) தேதி மாற்ற, 2) முகவரி மாற்ற, 3) ப்ரீபெய்ட், 4) ரத்து செய்ய. நிறுத்த STOP அனுப்பவும்."
        ),
        "ask_date": "எந்த தேதி வசதியாக இருக்கும்? கிடைக்கும் தேதிகள்: {valid_dates}.",
        "ask_slot": "{date} அன்று எந்த நேரம்? காலை, மதியம் அல்லது மாலை என அனுப்பவும்.",
        "invalid_date_past": "அந்த தேதி கடந்துவிட்டது. இவற்றில் ஒன்றைத் தேர்வு செய்யவும்: {valid_dates}.",
        "invalid_date_too_far": "3 நாட்களுக்குள் மட்டுமே டெலிவரி அமைக்க முடியும். தேதிகள்: {valid_dates}.",
        "invalid_date_sunday": "ஞாயிற்றுக்கிழமை டெலிவரி இல்லை. இவற்றில் ஒன்றைத் தேர்வு செய்யவும்: {valid_dates}.",
        "ask_address": "தயவுசெய்து முழு முகவரி, landmark மற்றும் 6 இலக்க பின்கோடை அனுப்பவும்.",
        "ask_address_missing": "நன்றி! ஆர்டர் {awb}-க்கு உங்கள் {missing} விவரத்தையும் அனுப்பவும்.",
        "pincode_unserviceable": (
            "மன்னிக்கவும், பின்கோடு {pincode} தற்போது சேவையில் இல்லை. உங்களை எங்கள் குழுவுடன் இணைக்கிறோம்."
        ),
        "refusal_offer_once": (
            "புரிகிறது. ஆர்டர் {awb} ரத்து செய்யும் முன்: 1) தேதி மாற்ற, 2) ப்ரீபெய்ட், அல்லது 3) ரத்து செய்ய."
        ),
        "confirm_reattempt": (
            "உறுதிப்படுத்தவும்: ஆர்டர் {awb} {date} ({slot}) அன்று மீண்டும் டெலிவரி செய்யலாமா? "
            "YES என அனுப்பவும் அல்லது வேறு தேதி/நேரம் குறிப்பிடவும்."
        ),
        "confirm_address": (
            "உறுதிப்படுத்தவும்: ஆர்டர் {awb} முகவரி {address_summary}, டெலிவரி {date} ({slot})? "
            "YES அல்லது மாற்ற NO என அனுப்பவும்."
        ),
        "confirm_prepaid": "உறுதிப்படுத்தவும்: ஆர்டர் {awb}-ஐ ப்ரீபெய்டாக மாற்றலாமா? YES அல்லது NO என அனுப்பவும்.",
        "confirm_rto": "உறுதிப்படுத்தவும்: ஆர்டர் {awb}-ஐ ரத்து (RTO) செய்யலாமா? YES அல்லது NO என அனுப்பவும்.",
        "resolved_reattempt": "முடிந்தது! ஆர்டர் {awb} {date} ({slot}) அன்று மீண்டும் டெலிவரி செய்யப்படும். நன்றி!",
        "resolved_address": "முடிந்தது! முகவரி மாற்றப்பட்டு ஆர்டர் {awb} {date} ({slot}) அன்று டெலிவரி ஆகும்.",
        "resolved_prepaid": "முடிந்தது! ஆர்டர் {awb} ப்ரீபெய்டாக மாற்றப்பட்டது. நன்றி!",
        "resolved_rto": "முடிந்தது! ஆர்டர் {awb} ரத்து (RTO) உறுதிப்படுத்தப்பட்டது.",
        "write_unknown_human": (
            "ஆர்டர் {awb} புதுப்பிப்பை இப்போது உறுதிப்படுத்த முடியவில்லை. எங்கள் குழு சரிபார்த்துத் தொடர்பு கொள்ளும்."
        ),
        "unclear_retry": (
            "மன்னிக்கவும், புரியவில்லை. 1) தேதி மாற்ற, 2) முகவரி மாற்ற, "
            "3) ப்ரீபெய்ட், 4) ரத்து (ஆர்டர் {awb})."
        ),
        "unclear_human": "ஆர்டர் {awb}-க்காக உங்களை எங்கள் ஆதரவுக் குழுவுடன் இணைக்கிறோம்.",
        "policy_no_refund": (
            "நான் டெலிவரி தேதி, முகவரி, ப்ரீபெய்ட் அல்லது ரத்து மட்டுமே உதவ முடியும். "
            "பணம் திரும்பத் தருவது/தள்ளுபடி வழங்க முடியாது."
        ),
        "abuse_close": (
            "மரியாதையுடன் உதவ விரும்புகிறோம், எனவே இந்த உரையாடல் மூடப்படுகிறது. "
            "உங்கள் ஆர்டர் {awb} ரத்து செய்யப்படவில்லை."
        ),
        "opt_out_done": "ஆர்டர் {awb} செய்திகள் நிறுத்தப்பட்டன. இனி செய்திகள் வராது.",
        "reminder": (
            "ஆர்டர் {awb} நினைவூட்டல்: தேதி/நேரம் அனுப்பி மீண்டும் திட்டமிடவும் அல்லது STOP அனுப்பவும். "
            "தேதிகள்: {valid_dates}."
        ),
        "confirm_cancelled": "சரி, ஆர்டர் {awb}-இல் மாற்றம் செய்யப்படவில்லை. 1) தேதி மாற்ற அல்லது 4) ரத்து.",
        "human_active": "எங்கள் குழு உறுப்பினர் ஆர்டர் {awb}-ஐ கவனிக்கிறார், விரைவில் பதிலளிப்பார்.",
        "already_closed": "ஆர்டர் {awb}-க்கான இந்த உரையாடல் மூடப்பட்டுள்ளது.",
        "action_disabled": "இந்த விருப்பம் தற்போது இல்லை. உங்களை எங்கள் குழுவுடன் இணைக்கிறோம்.",
    },
}


def format_slot(slot: str | None, language: str) -> str:
    lang = language if language in SLOT_LABELS else "en"
    if not slot:
        return ""
    return SLOT_LABELS[lang].get(slot, slot)


def render_template(key: str, language: str, **kwargs: Any) -> str:
    lang = language if language in _TEMPLATES else "en"
    template = _TEMPLATES[lang].get(key) or _TEMPLATES["en"].get(key) or key
    if "slot" in kwargs:
        kwargs["slot"] = format_slot(kwargs["slot"], lang)
    try:
        return template.format(**kwargs)
    except KeyError:
        return template
