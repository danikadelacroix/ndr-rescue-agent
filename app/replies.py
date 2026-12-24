"""The words the assistant says, in four languages.

Every reply is fixed text with a few blanks that code fills in. Nothing the
assistant says is written by a model, so it cannot promise what it should not.

en is English, hinglish is Hindi in Roman letters, hi is Hindi in Hindi
script, ta is Tamil in Tamil script. The four versions of a sentence sit
together so they can be checked against each other.
"""

from datetime import date

# Small words that fill the blanks.

# A slot as it is said inside a sentence: "... on Thursday, 24 Dec in the evening".
SLOTS = {
    "en": {"morning": "morning", "afternoon": "afternoon", "evening": "evening"},
    "hinglish": {"morning": "subah", "afternoon": "dopahar mein", "evening": "shaam ko"},
    "hi": {"morning": "सुबह", "afternoon": "दोपहर में", "evening": "शाम को"},
    "ta": {"morning": "காலையில்", "afternoon": "மதியம்", "evening": "மாலையில்"},
}
ENGLISH_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
ENGLISH_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
WEEKDAYS = {
    "en": ENGLISH_WEEKDAYS,
    "hinglish": ENGLISH_WEEKDAYS,
    "hi": ("सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"),
    "ta": ("திங்கட்கிழமை", "செவ்வாய்க்கிழமை", "புதன்கிழமை", "வியாழக்கிழமை", "வெள்ளிக்கிழமை", "சனிக்கிழமை", "ஞாயிற்றுக்கிழமை"),
}
MONTHS = {
    "en": ENGLISH_MONTHS,
    "hinglish": ENGLISH_MONTHS,
    "hi": ("जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"),
    "ta": ("ஜனவரி", "பிப்ரவரி", "மார்ச்", "ஏப்ரல்", "மே", "ஜூன்", "ஜூலை", "ஆகஸ்ட்", "செப்டம்பர்", "அக்டோபர்", "நவம்பர்", "டிசம்பர்"),
}

# The first message of a chat: a greeting, a few lines that fit the reason the
# delivery failed, and the way to stop the messages.
GREETING = {
    "en": "Hi {name}, this is Dellivery, the delivery partner for {brand}.",
    "hinglish": "Namaste {name}, hum Dellivery se hain, {brand} ke delivery partner.",
    "hi": "नमस्ते {name}, हम Dellivery से हैं, {brand} के डिलीवरी पार्टनर।",
    "ta": "வணக்கம் {name}, நாங்கள் {brand} நிறுவனத்தின் டெலிவரி பார்ட்னர் Dellivery.",
}
# The greeting when the order does not give both the customer's name and the brand.
GREETING_PLAIN = {
    "en": "Hi, this is Dellivery, your delivery partner.",
    "hinglish": "Namaste, hum Dellivery se hain, aapke delivery partner.",
    "hi": "नमस्ते, हम Dellivery से हैं, आपके डिलीवरी पार्टनर।",
    "ta": "வணக்கம், நாங்கள் உங்கள் டெலிவரி பார்ட்னர் Dellivery.",
}
STOP_LINE = {
    "en": "Reply STOP to stop these messages.",
    "hinglish": "Ye messages band karne ke liye STOP likhein.",
    "hi": "ये संदेश बंद करने के लिए STOP लिखें।",
    "ta": "இந்தச் செய்திகளை நிறுத்த STOP என்று அனுப்புங்கள்.",
}
ANY_REASON = "ANY_REASON"  # the opener for a reason code we do not know
OPENERS = {
    ANY_REASON: {
        "en": "We could not deliver your order ({item}) today. When should we try again? Please reply with a day and a time of day: morning, afternoon or evening.",
        "hinglish": "Aaj hum aapka order ({item}) deliver nahi kar paaye. Dobara kab aayein? Kripya din aur samay batayein: subah, dopahar ya shaam.",
        "hi": "आज हम आपका ऑर्डर ({item}) नहीं पहुँचा पाए। दोबारा कब आएँ? कृपया दिन और समय बताएँ: सुबह, दोपहर या शाम।",
        "ta": "இன்று உங்கள் ஆர்டரை ({item}) டெலிவரி செய்ய முடியவில்லை. நாங்கள் மீண்டும் எப்போது வரலாம்? தயவுசெய்து நாள் மற்றும் நேரத்தைச் சொல்லுங்கள்: காலை, மதியம் அல்லது மாலை.",
    },
    "CUSTOMER_NOT_REACHABLE": {
        "en": "We tried to deliver your order ({item}) today but could not reach you. When should we try again? Please reply with a day and a time of day: morning, afternoon or evening.",
        "hinglish": "Aaj hum aapka order ({item}) lekar aaye the, par aapse sampark nahi ho paaya. Dobara kab aayein? Kripya din aur samay batayein: subah, dopahar ya shaam.",
        "hi": "आज हम आपका ऑर्डर ({item}) लेकर आए थे, पर आपसे संपर्क नहीं हो पाया। दोबारा कब आएँ? कृपया दिन और समय बताएँ: सुबह, दोपहर या शाम।",
        "ta": "இன்று உங்கள் ஆர்டரை ({item}) கொண்டு வந்தோம், ஆனால் உங்களைத் தொடர்பு கொள்ள முடியவில்லை. நாங்கள் மீண்டும் எப்போது வரலாம்? தயவுசெய்து நாள் மற்றும் நேரத்தைச் சொல்லுங்கள்: காலை, மதியம் அல்லது மாலை.",
    },
    "ADDRESS_ISSUE": {
        "en": "We could not deliver your order ({item}) today because we could not find the address. Please reply with the full address, a nearby landmark and the 6-digit pincode.",
        "hinglish": "Aaj hum aapka order ({item}) deliver nahi kar paaye kyunki address nahi mil paaya. Kripya poora address, paas ka koi landmark aur 6 ank ka pincode bhejein.",
        "hi": "आज हम आपका ऑर्डर ({item}) नहीं पहुँचा पाए क्योंकि पता नहीं मिल पाया। कृपया पूरा पता, पास का कोई लैंडमार्क और 6 अंकों का पिनकोड भेजें।",
        "ta": "முகவரியைக் கண்டுபிடிக்க முடியாததால் இன்று உங்கள் ஆர்டரை ({item}) டெலிவரி செய்ய முடியவில்லை. தயவுசெய்து முழு முகவரி, அருகிலுள்ள லேண்ட்மார்க் மற்றும் 6 இலக்கப் பின்கோடை அனுப்புங்கள்.",
    },
    "FUTURE_DELIVERY_REQUESTED": {
        "en": "We could not deliver your order ({item}) today, and we understand another day suits you better. Which day and time of day should we come: morning, afternoon or evening?",
        "hinglish": "Aaj hum aapka order ({item}) deliver nahi kar paaye, aur humein pata chala ki aapke liye koi aur din theek rahega. Kis din aur kis samay aayein: subah, dopahar ya shaam?",
        "hi": "आज हम आपका ऑर्डर ({item}) नहीं पहुँचा पाए, और हमें पता चला कि आपके लिए कोई और दिन ठीक रहेगा। किस दिन और किस समय आएँ: सुबह, दोपहर या शाम?",
        "ta": "இன்று உங்கள் ஆர்டரை ({item}) டெலிவரி செய்ய முடியவில்லை. வேறு நாள் உங்களுக்கு வசதியாக இருக்கும் என்று அறிந்தோம். எந்த நாளில், எந்த நேரத்தில் நாங்கள் வரலாம்: காலை, மதியம் அல்லது மாலை?",
    },
    "CUSTOMER_REFUSED": {
        "en": "We could not deliver your order ({item}) today. If you still want it, please reply with a day and a time of day: morning, afternoon or evening. If you do not want it, reply CANCEL and we will arrange a return.",
        "hinglish": "Aaj hum aapka order ({item}) deliver nahi kar paaye. Agar aapko order chahiye, to kripya din aur samay batayein: subah, dopahar ya shaam. Agar nahi chahiye, to CANCEL likhein aur hum ise wapas bhej denge.",
        "hi": "आज हम आपका ऑर्डर ({item}) नहीं पहुँचा पाए। अगर आपको ऑर्डर चाहिए, तो कृपया दिन और समय बताएँ: सुबह, दोपहर या शाम। अगर नहीं चाहिए, तो CANCEL लिखें और हम इसे वापस भेज देंगे।",
        "ta": "இன்று உங்கள் ஆர்டரை ({item}) டெலிவரி செய்ய முடியவில்லை. இந்த ஆர்டர் உங்களுக்கு வேண்டுமென்றால், தயவுசெய்து நாள் மற்றும் நேரத்தைச் சொல்லுங்கள்: காலை, மதியம் அல்லது மாலை. வேண்டாம் என்றால், CANCEL என்று அனுப்புங்கள்; நாங்கள் அதைத் திருப்பி அனுப்புவோம்.",
    },
    "COD_NOT_READY": {
        "en": "We could not deliver your order ({item}) today because the cash payment was not ready. To pay online instead, reply PAY ONLINE. For a new delivery, reply with a day and a time of day: morning, afternoon or evening.",
        "hinglish": "Aaj hum aapka order ({item}) deliver nahi kar paaye kyunki payment ke liye cash taiyaar nahi tha. Online payment karne ke liye PAY ONLINE likhein. Nayi delivery ke liye din aur samay batayein: subah, dopahar ya shaam.",
        "hi": "आज हम आपका ऑर्डर ({item}) नहीं पहुँचा पाए क्योंकि भुगतान के लिए नकद राशि तैयार नहीं थी। ऑनलाइन भुगतान करने के लिए PAY ONLINE लिखें। नई डिलीवरी के लिए दिन और समय बताएँ: सुबह, दोपहर या शाम।",
        "ta": "பணம் தயாராக இல்லாததால் இன்று உங்கள் ஆர்டரை ({item}) டெலிவரி செய்ய முடியவில்லை. ஆன்லைனில் பணம் செலுத்த PAY ONLINE என்று அனுப்புங்கள். புதிய டெலிவரிக்கு நாள் மற்றும் நேரத்தைச் சொல்லுங்கள்: காலை, மதியம் அல்லது மாலை.",
    },
}

TEXT = {
    # Reading a request back. Nothing is written to the TMS until the customer says yes to one of these.
    "read_back_reattempt": {
        "en": "To confirm: we will deliver on {day} in the {slot}.",
        "hinglish": "Confirm kar lete hain: hum aapka order {day}, {slot} deliver karenge.",
        "hi": "पुष्टि के लिए: हम आपका ऑर्डर {day}, {slot} पहुँचाएँगे।",
        "ta": "உறுதிப்படுத்த: உங்கள் ஆர்டரை {day} அன்று {slot} டெலிவரி செய்வோம்.",
    },
    "read_back_address": {
        "en": "To confirm, the new address is: {address}.",
        "hinglish": "Confirm kar lete hain, naya address yeh hai: {address}.",
        "hi": "पुष्टि के लिए, नया पता यह है: {address}।",
        "ta": "உறுதிப்படுத்த, புதிய முகவரி: {address}.",
    },
    "read_back_address_and_reattempt": {
        "en": "To confirm, the new address is: {address}. We will deliver there on {day} in the {slot}.",
        "hinglish": "Confirm kar lete hain, naya address yeh hai: {address}. Hum wahan {day}, {slot} deliver karenge.",
        "hi": "पुष्टि के लिए, नया पता यह है: {address}। हम वहाँ {day}, {slot} डिलीवरी करेंगे।",
        "ta": "உறுதிப்படுத்த, புதிய முகவரி: {address}. அங்கு {day} அன்று {slot} டெலிவரி செய்வோம்.",
    },
    "read_back_prepaid": {
        "en": "To confirm: we will switch this order to online payment and you will receive a payment link.",
        "hinglish": "Confirm kar lete hain: hum is order ko online payment mein badal denge aur aapko payment link mil jayega.",
        "hi": "पुष्टि के लिए: हम इस ऑर्डर को ऑनलाइन भुगतान में बदल देंगे और आपको भुगतान का लिंक मिल जाएगा।",
        "ta": "உறுதிப்படுத்த: இந்த ஆர்டரை ஆன்லைனில் பணம் செலுத்தும் முறைக்கு மாற்றுவோம்; பணம் செலுத்துவதற்கான லிங்க் உங்களுக்கு வரும்.",
    },
    "read_back_rto": {
        "en": "To confirm: we will cancel the delivery and return the parcel.",
        "hinglish": "Confirm kar lete hain: hum delivery cancel karke parcel wapas bhej denge.",
        "hi": "पुष्टि के लिए: हम डिलीवरी रद्द करके पार्सल वापस भेज देंगे।",
        "ta": "உறுதிப்படுத்த: டெலிவரியை ரத்து செய்து பார்சலைத் திருப்பி அனுப்புவோம்.",
    },
    "is_this_correct": {
        "en": "Is this correct?",
        "hinglish": "Kya yeh sahi hai?",
        "hi": "क्या यह सही है?",
        "ta": "இது சரியா?",
    },
    "yes_or_no": {
        "en": "Please reply yes or no.",
        "hinglish": "Kripya haan ya nahi mein jawab dein.",
        "hi": "कृपया हाँ या नहीं में जवाब दें।",
        "ta": "தயவுசெய்து ஆம் அல்லது இல்லை என்று பதிலளியுங்கள்.",
    },
    # Said before the read-back when the day or time asked for cannot be booked and the nearest one is offered.
    "why_sunday": {
        "en": "We do not deliver on Sundays.",
        "hinglish": "Hum Sunday ko delivery nahi karte.",
        "hi": "हम रविवार को डिलीवरी नहीं करते।",
        "ta": "ஞாயிற்றுக்கிழமைகளில் நாங்கள் டெலிவரி செய்வதில்லை.",
    },
    "why_too_far": {
        "en": "We can book up to three days ahead.",
        "hinglish": "Hum sirf agle teen din tak ki booking kar sakte hain.",
        "hi": "हम केवल अगले तीन दिनों तक की बुकिंग कर सकते हैं।",
        "ta": "அடுத்த மூன்று நாட்களுக்குள் உள்ள ஒரு நாளுக்கு மட்டுமே டெலிவரியை முன்பதிவு செய்ய முடியும்.",
    },
    "why_slot_over": {
        "en": "That time has already passed today.",
        "hinglish": "Aaj ka woh samay nikal chuka hai.",
        "hi": "आज का वह समय निकल चुका है।",
        "ta": "இன்று அந்த நேரம் ஏற்கனவே கடந்துவிட்டது.",
    },
    "why_date_gone": {
        "en": "That day has passed.",
        "hinglish": "Woh din nikal chuka hai.",
        "hi": "वह दिन निकल चुका है।",
        "ta": "அந்த நாள் கடந்துவிட்டது.",
    },
    # How an address is read back. Line 1 and the landmark stay exactly as the customer typed them.
    "address_with_landmark": {
        "en": "{line1}, landmark {landmark}, pincode {pincode}",
        "hinglish": "{line1}, landmark {landmark}, pincode {pincode}",
        "hi": "{line1}, लैंडमार्क {landmark}, पिनकोड {pincode}",
        "ta": "{line1}, லேண்ட்மார்க் {landmark}, பின்கோடு {pincode}",
    },
    "address_without_landmark": {
        "en": "{line1}, pincode {pincode}",
        "hinglish": "{line1}, pincode {pincode}",
        "hi": "{line1}, पिनकोड {pincode}",
        "ta": "{line1}, பின்கோடு {pincode}",
    },
    "landmark_hint": {
        "en": 'No landmark was given. You can add one by replying, for example, "near City Mall".',
        "hinglish": 'Landmark nahi diya gaya hai. Aap chahein to likh kar jod dein, jaise "City Mall ke paas".',
        "hi": 'कोई लैंडमार्क नहीं दिया गया है। आप चाहें तो लिखकर जोड़ दें, जैसे "City Mall के पास"।',
        "ta": 'லேண்ட்மார்க் எதுவும் கொடுக்கப்படவில்லை. விரும்பினால் சேர்க்கலாம், உதாரணமாக "City Mall அருகில்".',
    },
    # After the TMS has confirmed the write. A statement, never a question.
    "done_reattempt": {
        "en": "Done. Your delivery is booked for {day} in the {slot}. Thank you.",
        "hinglish": "Ho gaya. Aapka order {day}, {slot} deliver hoga. Dhanyavaad.",
        "hi": "हो गया। आपका ऑर्डर {day}, {slot} पहुँचाया जाएगा। धन्यवाद।",
        "ta": "முடிந்தது. உங்கள் ஆர்டர் {day} அன்று {slot} டெலிவரி செய்யப்படும். நன்றி.",
    },
    "done_address": {
        "en": "Done. Your address is updated and will be used for the next delivery attempt. Thank you.",
        "hinglish": "Ho gaya. Aapka address update ho gaya hai aur agli delivery isi address par hogi. Dhanyavaad.",
        "hi": "हो गया। आपका पता अपडेट हो गया है और अगली डिलीवरी इसी पते पर होगी। धन्यवाद।",
        "ta": "முடிந்தது. உங்கள் முகவரி புதுப்பிக்கப்பட்டது; அடுத்த டெலிவரி இந்த முகவரிக்கு வரும். நன்றி.",
    },
    "done_address_and_reattempt": {
        "en": "Done. Your address is updated and your delivery is booked for {day} in the {slot}. Thank you.",
        "hinglish": "Ho gaya. Aapka address update ho gaya hai aur aapka order {day}, {slot} deliver hoga. Dhanyavaad.",
        "hi": "हो गया। आपका पता अपडेट हो गया है और आपका ऑर्डर {day}, {slot} पहुँचाया जाएगा। धन्यवाद।",
        "ta": "முடிந்தது. உங்கள் முகவரி புதுப்பிக்கப்பட்டது; உங்கள் ஆர்டர் {day} அன்று {slot} டெலிவரி செய்யப்படும். நன்றி.",
    },
    "done_prepaid": {
        "en": "Done. This order is switched to online payment. The payment link will reach you separately. Thank you.",
        "hinglish": "Ho gaya. Yeh order online payment mein badal diya gaya hai. Payment link aapko alag se milega. Dhanyavaad.",
        "hi": "हो गया। यह ऑर्डर ऑनलाइन भुगतान में बदल दिया गया है। भुगतान का लिंक आपको अलग से मिलेगा। धन्यवाद।",
        "ta": "முடிந்தது. இந்த ஆர்டர் ஆன்லைனில் பணம் செலுத்தும் முறைக்கு மாற்றப்பட்டது. பணம் செலுத்துவதற்கான லிங்க் உங்களுக்குத் தனியாக வரும். நன்றி.",
    },
    "done_rto": {
        "en": "Done. The delivery is cancelled and the parcel will be returned. Thank you.",
        "hinglish": "Ho gaya. Delivery cancel kar di gayi hai aur parcel wapas bhej diya jayega. Dhanyavaad.",
        "hi": "हो गया। डिलीवरी रद्द कर दी गई है और पार्सल वापस भेज दिया जाएगा। धन्यवाद।",
        "ta": "முடிந்தது. டெலிவரி ரத்து செய்யப்பட்டது; பார்சல் திருப்பி அனுப்பப்படும். நன்றி.",
    },
    # The answer to any message that arrives after the chat has closed.
    "status_reattempt": {
        "en": "Your delivery is already booked for {day} in the {slot}.",
        "hinglish": "Aapki delivery pehle se book hai: {day}, {slot}.",
        "hi": "आपकी डिलीवरी पहले से बुक है: {day}, {slot}।",
        "ta": "உங்கள் டெலிவரி ஏற்கனவே முன்பதிவு செய்யப்பட்டுள்ளது: {day} அன்று {slot}.",
    },
    "status_address": {
        "en": "Your address is already updated for the next delivery attempt.",
        "hinglish": "Aapka address agli delivery ke liye pehle hi update ho chuka hai.",
        "hi": "आपका पता अगली डिलीवरी के लिए पहले ही अपडेट हो चुका है।",
        "ta": "அடுத்த டெலிவரிக்காக உங்கள் முகவரி ஏற்கனவே புதுப்பிக்கப்பட்டுள்ளது.",
    },
    "status_address_and_reattempt": {
        "en": "Your address is already updated and your delivery is booked for {day} in the {slot}.",
        "hinglish": "Aapka address pehle hi update ho chuka hai aur aapki delivery book hai: {day}, {slot}.",
        "hi": "आपका पता पहले ही अपडेट हो चुका है और आपकी डिलीवरी बुक है: {day}, {slot}।",
        "ta": "உங்கள் முகவரி ஏற்கனவே புதுப்பிக்கப்பட்டுள்ளது; உங்கள் டெலிவரி முன்பதிவு செய்யப்பட்டுள்ளது: {day} அன்று {slot}.",
    },
    "status_prepaid": {
        "en": "This order is already switched to online payment. The payment link will reach you separately.",
        "hinglish": "Yeh order pehle hi online payment mein badal diya gaya hai. Payment link aapko alag se milega.",
        "hi": "यह ऑर्डर पहले ही ऑनलाइन भुगतान में बदल दिया गया है। भुगतान का लिंक आपको अलग से मिलेगा।",
        "ta": "இந்த ஆர்டர் ஏற்கனவே ஆன்லைனில் பணம் செலுத்தும் முறைக்கு மாற்றப்பட்டுள்ளது. பணம் செலுத்துவதற்கான லிங்க் உங்களுக்குத் தனியாக வரும்.",
    },
    "status_rto": {
        "en": "The delivery is already cancelled and the parcel is being returned.",
        "hinglish": "Delivery pehle hi cancel ho chuki hai aur parcel wapas bheja ja raha hai.",
        "hi": "डिलीवरी पहले ही रद्द हो चुकी है और पार्सल वापस भेजा जा रहा है।",
        "ta": "டெலிவரி ஏற்கனவே ரத்து செய்யப்பட்டுள்ளது; பார்சல் திருப்பி அனுப்பப்படுகிறது.",
    },
    # Asking for what is missing: one question per reply.
    "ask_day_and_slot": {
        "en": "Please tell me a day (today, tomorrow or the day after tomorrow) and a time of day: morning, afternoon or evening.",
        "hinglish": "Kripya din (aaj, kal ya parso) aur samay batayein: subah, dopahar ya shaam.",
        "hi": "कृपया दिन (आज, कल या परसों) और समय बताएँ: सुबह, दोपहर या शाम।",
        "ta": "தயவுசெய்து எந்த நாள் (இன்று, நாளை அல்லது நாளை மறுநாள்), எந்த நேரம் என்று சொல்லுங்கள்: காலை, மதியம் அல்லது மாலை.",
    },
    "ask_day": {
        "en": "Which day would suit you: today, tomorrow or the day after tomorrow?",
        "hinglish": "Kaun sa din theek rahega: aaj, kal ya parso?",
        "hi": "कौन सा दिन ठीक रहेगा: आज, कल या परसों?",
        "ta": "எந்த நாள் வசதியாக இருக்கும்: இன்று, நாளை அல்லது நாளை மறுநாள்?",
    },
    "ask_slot": {
        "en": "Which time of day would suit you: morning, afternoon or evening?",
        "hinglish": "Kaun sa samay theek rahega: subah, dopahar ya shaam?",
        "hi": "कौन सा समय ठीक रहेगा: सुबह, दोपहर या शाम?",
        "ta": "எந்த நேரம் வசதியாக இருக்கும்: காலை, மதியம் அல்லது மாலை?",
    },
    "ask_pincode": {
        "en": "Please send the 6-digit pincode for this address.",
        "hinglish": "Kripya is address ka 6 ank ka pincode bhejein.",
        "hi": "कृपया इस पते का 6 अंकों का पिनकोड भेजें।",
        "ta": "தயவுசெய்து இந்த முகவரியின் 6 இலக்கப் பின்கோடை அனுப்புங்கள்.",
    },
    "pincode_not_six_digits": {
        "en": "{pincode} is not a valid pincode: a pincode has 6 digits. Please send only the 6-digit pincode.",
        "hinglish": "{pincode} sahi pincode nahi hai: pincode mein 6 ank hote hain. Kripya sirf 6 ank ka pincode bhejein.",
        "hi": "{pincode} सही पिनकोड नहीं है: पिनकोड में 6 अंक होते हैं। कृपया केवल 6 अंकों का पिनकोड भेजें।",
        "ta": "{pincode} சரியான பின்கோடு அல்ல: பின்கோடில் 6 இலக்கங்கள் இருக்கும். தயவுசெய்து 6 இலக்கப் பின்கோடை மட்டும் அனுப்புங்கள்.",
    },
    "pincode_not_served": {
        "en": "We do not deliver to pincode {pincode}. If the pincode is different, please send it. Otherwise our team will contact you.",
        "hinglish": "Hum pincode {pincode} par delivery nahi karte. Agar pincode alag hai to kripya sahi pincode bhejein. Nahi to hamari team aapse sampark karegi.",
        "hi": "हम पिनकोड {pincode} पर डिलीवरी नहीं करते। अगर पिनकोड अलग है तो कृपया सही पिनकोड भेजें। नहीं तो हमारी टीम आपसे संपर्क करेगी।",
        "ta": "பின்கோடு {pincode} பகுதிக்கு நாங்கள் டெலிவரி செய்வதில்லை. பின்கோடு வேறு என்றால் தயவுசெய்து சரியான பின்கோடை அனுப்புங்கள். இல்லையெனில் எங்கள் குழு உங்களைத் தொடர்பு கொள்ளும்.",
    },
    "pincode_not_checked": {
        "en": "We could not check that pincode just now. Please send the pincode once more.",
        "hinglish": "Abhi hum us pincode ko check nahi kar paaye. Kripya pincode ek baar phir bhejein.",
        "hi": "अभी हम उस पिनकोड की जाँच नहीं कर पाए। कृपया पिनकोड एक बार फिर भेजें।",
        "ta": "இப்போது அந்தப் பின்கோடைச் சரிபார்க்க முடியவில்லை. தயவுசெய்து பின்கோடை மீண்டும் ஒருமுறை அனுப்புங்கள்.",
    },
    "ask_what_to_change": {
        "en": "No problem. Which day and time of day would suit you?",
        "hinglish": "Koi baat nahi. Kaun sa din aur samay theek rahega?",
        "hi": "कोई बात नहीं। कौन सा दिन और समय ठीक रहेगा?",
        "ta": "பரவாயில்லை. எந்த நாள், எந்த நேரம் வசதியாக இருக்கும்?",
    },
    "ask_address": {
        "en": "Please send the full address with its pincode, in one message.",
        "hinglish": "Kripya poora address pincode ke saath ek hi message mein bhejein.",
        "hi": "कृपया पूरा पता पिनकोड के साथ एक ही संदेश में भेजें।",
        "ta": "தயவுசெய்து முழு முகவரியைப் பின்கோடுடன் ஒரே செய்தியில் அனுப்புங்கள்.",
    },
    "ask_address_again": {
        "en": "No problem. Please send the correct address with its pincode.",
        "hinglish": "Koi baat nahi. Kripya sahi address pincode ke saath bhejein.",
        "hi": "कोई बात नहीं। कृपया सही पता पिनकोड के साथ भेजें।",
        "ta": "பரவாயில்லை. தயவுசெய்து சரியான முகவரியைப் பின்கோடுடன் அனுப்புங்கள்.",
    },
    # Replies that never lead to a write.
    "help": {
        "en": "I can only help with this delivery. Please tell me a day and a time of day (morning, afternoon or evening) for a new delivery, or send the correct address with its pincode.",
        "hinglish": "Yahan sirf is delivery ke baare mein madad mil sakti hai. Nayi delivery ke liye kripya din aur samay (subah, dopahar ya shaam) batayein, ya sahi address pincode ke saath bhejein.",
        "hi": "यहाँ केवल इस डिलीवरी के बारे में मदद मिल सकती है। नई डिलीवरी के लिए कृपया दिन और समय (सुबह, दोपहर या शाम) बताएँ, या सही पता पिनकोड के साथ भेजें।",
        "ta": "இங்கு இந்த டெலிவரி பற்றி மட்டுமே உதவ முடியும். புதிய டெலிவரிக்குத் தயவுசெய்து நாள் மற்றும் நேரத்தை (காலை, மதியம் அல்லது மாலை) சொல்லுங்கள், அல்லது சரியான முகவரியைப் பின்கோடுடன் அனுப்புங்கள்.",
    },
    "no_price_change": {
        "en": "I cannot change the price or pay anything back in this chat. I can arrange a new delivery or a return of the parcel. Which would you like?",
        "hinglish": "Is chat mein keemat badalna ya paise lautana sambhav nahi hai. Hum nayi delivery ya parcel ki wapsi ka intezaam kar sakte hain. Kripya batayein, inmein se kya karein?",
        "hi": "इस चैट में कीमत बदलना या पैसे लौटाना संभव नहीं है। हम नई डिलीवरी या पार्सल की वापसी का इंतज़ाम कर सकते हैं। कृपया बताएँ, इनमें से क्या करें?",
        "ta": "இந்த உரையாடலில் விலையை மாற்றவோ பணத்தைத் திருப்பித் தரவோ இயலாது. புதிய டெலிவரி அல்லது பார்சலைத் திருப்பி அனுப்புவதை ஏற்பாடு செய்யலாம். உங்களுக்கு எது வேண்டும்?",
    },
    "polite_close": {
        "en": "I am sorry for the trouble. If you would like to speak to our team, you can reach them at {contact}. Reply STOP if you do not want any more messages.",
        "hinglish": "Aapko hui pareshani ke liye hum maafi chahte hain. Hamari team se baat karne ke liye {contact} par sampark karein. Agar aur messages nahi chahiye to STOP likhein.",
        "hi": "आपको हुई परेशानी के लिए हमें खेद है। हमारी टीम से बात करने के लिए {contact} पर संपर्क करें। अगर और संदेश नहीं चाहिए तो STOP लिखें।",
        "ta": "ஏற்பட்ட சிரமத்திற்கு வருந்துகிறோம். எங்கள் குழுவுடன் பேச {contact} என்ற முகவரியில் தொடர்பு கொள்ளலாம். மேலும் செய்திகள் வேண்டாம் என்றால் STOP என்று அனுப்புங்கள்.",
    },
    "opted_out": {
        "en": "You will not receive any more messages about this order.",
        "hinglish": "Ab aapko is order ke baare mein koi message nahi bheja jayega.",
        "hi": "अब आपको इस ऑर्डर के बारे में कोई संदेश नहीं भेजा जाएगा।",
        "ta": "இந்த ஆர்டர் பற்றி இனி உங்களுக்கு எந்தச் செய்தியும் அனுப்பப்படாது.",
    },
    # When something could not be done.
    "could_not_book": {
        "en": "Sorry, we could not book that. Please choose another day and time of day.",
        "hinglish": "Maaf kijiye, yeh booking nahi ho paayi. Kripya koi aur din aur samay chunein.",
        "hi": "माफ़ कीजिए, यह बुकिंग नहीं हो पाई। कृपया कोई और दिन और समय चुनें।",
        "ta": "மன்னிக்கவும், அதை முன்பதிவு செய்ய முடியவில்லை. தயவுசெய்து வேறு நாள் மற்றும் நேரத்தைத் தேர்ந்தெடுங்கள்.",
    },
    "could_not_do": {
        "en": "Sorry, we could not do that here. Our team will look into it and contact you.",
        "hinglish": "Maaf kijiye, yeh yahan nahi ho paaya. Hamari team ise dekhegi aur aapse sampark karegi.",
        "hi": "माफ़ कीजिए, यह यहाँ नहीं हो पाया। हमारी टीम इसे देखेगी और आपसे संपर्क करेगी।",
        "ta": "மன்னிக்கவும், அதை இங்கு செய்ய முடியவில்லை. எங்கள் குழு இதைப் பார்த்து உங்களைத் தொடர்பு கொள்ளும்.",
    },
    "not_confirmed_yet": {
        "en": "We have received your request and will confirm it shortly.",
        "hinglish": "Aapki request mil gayi hai. Hum jald hi confirm karenge.",
        "hi": "आपका अनुरोध मिल गया है। हम जल्द ही इसकी पुष्टि करेंगे।",
        "ta": "உங்கள் கோரிக்கை கிடைத்தது. விரைவில் உறுதிப்படுத்துவோம்.",
    },
    "already_arranged": {
        "en": "This order already has a request on it, so I cannot change it here. Our team will contact you.",
        "hinglish": "Is order par pehle se ek request darj hai, isliye ise yahan badla nahi ja sakta. Hamari team aapse sampark karegi.",
        "hi": "इस ऑर्डर पर पहले से एक अनुरोध दर्ज है, इसलिए इसे यहाँ बदला नहीं जा सकता। हमारी टीम आपसे संपर्क करेगी।",
        "ta": "இந்த ஆர்டருக்கு ஏற்கனவே ஒரு கோரிக்கை பதிவாகியுள்ளது, எனவே இங்கு மாற்ற முடியாது. எங்கள் குழு உங்களைத் தொடர்பு கொள்ளும்.",
    },
    # Something broke on our side while acting on a message. It promises nothing about the request.
    "trouble": {
        "en": "Sorry, something went wrong on our side. Your message is saved and our team will get back to you.",
        "hinglish": "Maaf kijiye, hamari taraf se kuch gadbad ho gayi. Aapka message save hai aur hamari team aapse sampark karegi.",
        "hi": "माफ़ कीजिए, हमारी तरफ़ से कुछ गड़बड़ हो गई। आपका संदेश सुरक्षित है और हमारी टीम आपसे संपर्क करेगी।",
        "ta": "மன்னிக்கவும், எங்கள் பக்கத்தில் ஒரு சிக்கல் ஏற்பட்டது. உங்கள் செய்தி சேமிக்கப்பட்டுள்ளது, எங்கள் குழு உங்களைத் தொடர்பு கொள்ளும்.",
    },
    "timed_out": {
        "en": "Sorry, this chat has timed out, so I cannot make changes here any more.",
        "hinglish": "Maaf kijiye, is chat ka samay khatm ho gaya hai, isliye ab yahan badlaav nahi ho sakte.",
        "hi": "माफ़ कीजिए, इस चैट का समय समाप्त हो गया है, इसलिए अब यहाँ बदलाव नहीं हो सकते।",
        "ta": "மன்னிக்கவும், இந்த உரையாடலின் நேரம் முடிந்துவிட்டது, எனவே இனி இங்கு மாற்றங்கள் செய்ய முடியாது.",
    },
    # The one reminder to a customer who has not replied: this line, then the
    # question the chat is waiting on, then the way to stop. It is sent by the
    # timer, never as the answer to a message.
    "still_waiting": {
        "en": "We are still waiting for your reply about this delivery.",
        "hinglish": "Is delivery ke baare mein hum abhi bhi aapke jawab ka intezaar kar rahe hain.",
        "hi": "इस डिलीवरी के बारे में हम अभी भी आपके जवाब का इंतज़ार कर रहे हैं।",
        "ta": "இந்த டெலிவரி பற்றி உங்கள் பதிலுக்காக இன்னும் காத்திருக்கிறோம்.",
    },
    # The question in the reminder when the customer has not asked for anything yet.
    "reminder_question": {
        "en": "Please reply with a day and a time of day (morning, afternoon or evening), or send the correct address with its pincode.",
        "hinglish": "Kripya din aur samay (subah, dopahar ya shaam) batayein, ya sahi address pincode ke saath bhejein.",
        "hi": "कृपया दिन और समय (सुबह, दोपहर या शाम) बताएँ, या सही पता पिनकोड के साथ भेजें।",
        "ta": "தயவுசெய்து நாள் மற்றும் நேரத்தை (காலை, மதியம் அல்லது மாலை) சொல்லுங்கள், அல்லது சரியான முகவரியைப் பின்கோடுடன் அனுப்புங்கள்.",
    },
}


def say(language: str, situation: str, **blanks) -> str:
    """The reply for a situation, in the given language, with its blanks filled in."""
    versions = TEXT[situation]
    return versions.get(language, versions["en"]).format(**blanks)


def opener(
    language: str, reason_code: str | None, name: str | None = None, brand: str | None = None, item: str | None = None
) -> str:
    """The first message of a chat, for the reason the delivery failed.

    An order can come without a name, a brand or an item. The greeting uses
    the name and the brand only when it has both, and the item is named only
    when it is known. No gap is ever left in the sentence.
    """
    if language not in GREETING:
        language = "en"
    greeting = GREETING[language].format(name=name, brand=brand) if name and brand else GREETING_PLAIN[language]
    body = (OPENERS.get(reason_code) or OPENERS[ANY_REASON])[language]
    body = body.format(item=item) if item else body.replace(" ({item})", "")
    return " ".join([greeting, body, STOP_LINE[language]])


def day_in_words(language: str, day: date) -> str:
    """A date as it is read back: "Thursday, 24 Dec"."""
    if language not in WEEKDAYS:
        language = "en"
    return f"{WEEKDAYS[language][day.weekday()]}, {day.day} {MONTHS[language][day.month - 1]}"


def slot_in_words(language: str, slot: str) -> str:
    return SLOTS.get(language, SLOTS["en"])[slot]
