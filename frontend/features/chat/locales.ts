import type {
  ChatLanguageCode,
  CustomerChatLocaleCopy,
} from "./types";

export const SUPPORTED_CHAT_LANGUAGES: readonly ChatLanguageCode[] = [
  "en",
  "hi",
  "hinglish",
  "ta",
] as const;

export const CUSTOMER_CHAT_LOCALES: Record<ChatLanguageCode, CustomerChatLocaleCopy> = {
  en: {
    code: "en",
    nativeLabel: "English",
    englishName: "English",
    brandSubtitle: "Delivery Support Chat",
    languageSelectorLabel: "Choose conversation language",
    shipmentContextHeading: "Parcel Summary",
    shipmentNotLinkedLabel: "No live parcel linked right now",
    unavailableTitle: "Customer chat is not connected yet",
    unavailableDescription:
      "Live parcel details and messaging are temporarily unavailable here. Please wait for an official delivery link before sending instructions.",
    emptyThreadMessage: "No messages yet in this conversation.",
    quickRepliesHeading: "How can we help with your delivery?",
    quickRepliesSubheading:
      "Supported delivery options (disabled until live chat is connected)",
    quickRepliesDisabledNotice:
      "Preview of supported delivery requests — actions are disabled until live messaging is active.",
    journeyDetailsToggleLabel: "View details for each delivery option",
    composerLabel: "Write a message to delivery support",
    composerPlaceholder: "Live messaging is not connected yet...",
    composerDisabledNotice:
      "Sending messages is currently disabled while live delivery chat is offline.",
    sendButtonLabel: "Send",
    roleLabels: {
      customer: "You",
      assistant: "ParcelResQ Assistant",
      operator: "Support Specialist",
      system: "Delivery Update",
    },
    stateLabels: {
      sending: "Sending",
      sent: "Sent",
      failed: "Not sent",
      received: "Received",
      persisted: "Saved",
      accepted: "Submitted",
      delivered: "Delivered",
      read: "Viewed",
    },
    privacyNotice:
      "Reply STOP anytime to stop delivery updates. Never share banking PINs or passwords here.",
    journeys: [
      {
        id: "confirm_delivery",
        quickReplyLabel: "Confirm delivery wanted",
        title: "Confirm delivery wanted",
        guidanceText:
          "Let the courier know you are available to receive the parcel on the next attempt.",
        sampleReplyText: "Yes, I want this parcel delivered on the next attempt.",
      },
      {
        id: "reschedule_date",
        quickReplyLabel: "Request another delivery date",
        title: "Request another delivery date",
        guidanceText:
          "Choose a date within the next 3 days (excluding Sundays) and pick morning, afternoon, or evening.",
        sampleReplyText:
          "Please reschedule my delivery to tomorrow afternoon.",
      },
      {
        id: "correct_address",
        quickReplyLabel: "Correct delivery address",
        title: "Correct delivery address",
        guidanceText:
          "Share your house or flat number, a nearby landmark, and your 6-digit pincode.",
        sampleReplyText:
          "I need to share my house number, nearby landmark, and pincode.",
      },
      {
        id: "cod_not_ready",
        quickReplyLabel: "Not ready for Cash on Delivery",
        title: "Cash on Delivery (COD) support",
        guidanceText:
          "Request an official online payment option if available, or reschedule when Cash on Delivery is ready.",
        sampleReplyText:
          "I do not have cash ready right now and would like to pay online or reschedule.",
      },
      {
        id: "opt_out",
        quickReplyLabel: "Opt out (STOP)",
        title: "Stop delivery messages (STOP)",
        guidanceText:
          "Reply STOP if you no longer wish to receive automated delivery messages for this number.",
        sampleReplyText: "STOP",
      },
      {
        id: "never_ordered",
        quickReplyLabel: "Never ordered this parcel",
        title: "Did not order this parcel",
        guidanceText:
          "Let us know immediately if you never placed this order so the delivery can be cancelled and returned.",
        sampleReplyText: "I did not place this order. Please do not deliver it.",
      },
      {
        id: "human_assistance",
        quickReplyLabel: "Talk to support agent",
        title: "Request human assistance",
        guidanceText:
          "Ask a delivery support specialist to review your shipment directly.",
        sampleReplyText: "Please connect me with a human support agent.",
      },
    ],
  },

  hi: {
    code: "hi",
    nativeLabel: "हिन्दी",
    englishName: "Hindi",
    brandSubtitle: "डिलीवरी सहायता चैट",
    languageSelectorLabel: "भाषा चुनें",
    shipmentContextHeading: "पार्सल विवरण",
    shipmentNotLinkedLabel: "अभी कोई सक्रिय पार्सल जुड़ा नहीं है",
    unavailableTitle: "ग्राहक चैट अभी कनेक्ट नहीं है",
    unavailableDescription:
      "लाइव पार्सल जानकारी और संदेश सेवा अभी उपलब्ध नहीं है। कृपया सक्रिय लिंक मिलने पर ही निर्देश भेजें।",
    emptyThreadMessage: "इस बातचीत में अभी कोई संदेश नहीं है।",
    quickRepliesHeading: "हम आपकी डिलीवरी में कैसे मदद कर सकते हैं?",
    quickRepliesSubheading:
      "उपलब्ध डिलीवरी विकल्प (लाइव चैट जुड़ने तक अक्षम)",
    quickRepliesDisabledNotice:
      "यह त्वरित विकल्पों का पूर्वावलोकन है — लाइव सेवा चालू होने तक सभी बटन बंद हैं।",
    journeyDetailsToggleLabel: "प्रत्येक डिलीवरी विकल्प का विवरण देखें",
    composerLabel: "डिलीवरी सहायता के लिए संदेश लिखें",
    composerPlaceholder: "लाइव संदेश सेवा अभी उपलब्ध नहीं है...",
    composerDisabledNotice:
      "लाइव डिलीवरी चैट बंद होने के कारण अभी संदेश भेजना अक्षम है।",
    sendButtonLabel: "भेजें",
    roleLabels: {
      customer: "आप",
      assistant: "ParcelResQ सहायक",
      operator: "सहायता प्रतिनिधि",
      system: "डिलीवरी अपडेट",
    },
    stateLabels: {
      sending: "भेजा जा रहा है",
      sent: "भेजा गया",
      failed: "भेजा नहीं गया",
      received: "प्राप्त",
      persisted: "सहेजा गया",
      accepted: "प्रस्तुत",
      delivered: "पहुँचाया गया",
      read: "देखा गया",
    },
    privacyNotice:
      "संदेश बंद करने के लिए STOP लिखें। यहाँ कभी भी अपना पिन या पासवर्ड साझा न करें।",
    journeys: [
      {
        id: "confirm_delivery",
        quickReplyLabel: "डिलीवरी की पुष्टि करें",
        title: "डिलीवरी लेना चाहते हैं",
        guidanceText:
          "बताएं कि आप अगले डिलीवरी प्रयास में पार्सल लेने के लिए उपलब्ध हैं।",
        sampleReplyText: "हाँ, मुझे यह पार्सल अगले प्रयास में चाहिए।",
      },
      {
        id: "reschedule_date",
        quickReplyLabel: "नई डिलीवरी तारीख चुनें",
        title: "अन्य डिलीवरी तारीख अनुरोध",
        guidanceText:
          "रविवार को छोड़कर अगले 3 दिनों की तारीख और सुबह, दोपहर या शाम का समय चुनें।",
        sampleReplyText:
          "कृपया मेरी डिलीवरी कल दोपहर के समय निर्धारित करें।",
      },
      {
        id: "correct_address",
        quickReplyLabel: "डिलीवरी पता सुधारें",
        title: "सही पता साझा करें",
        guidanceText:
          "कृपया मकान/फ्लैट नंबर, नजदीकी लैंडमार्क और 6 अंकों का पिनकोड साझा करें।",
        sampleReplyText:
          "मुझे अपना मकान नंबर, नजदीकी लैंडमार्क और पिनकोड अपडेट करना है।",
      },
      {
        id: "cod_not_ready",
        quickReplyLabel: "नकद भुगतान तैयार नहीं है",
        title: "कैश ऑन डिलीवरी (COD) सहायता",
        guidanceText:
          "उपलब्ध होने पर ऑनलाइन भुगतान विकल्प चुनें या नकद तैयार होने की तारीख बताएं।",
        sampleReplyText:
          "मेरे पास अभी नकद नहीं है, मैं ऑनलाइन भुगतान करना या तारीख बदलना चाहता हूँ।",
      },
      {
        id: "opt_out",
        quickReplyLabel: "संदेश बंद करें (STOP)",
        title: "संदेश प्राप्त करना बंद करें (STOP)",
        guidanceText:
          "यदि आप इस नंबर पर आगे डिलीवरी संदेश नहीं चाहते हैं तो STOP लिखें।",
        sampleReplyText: "STOP",
      },
      {
        id: "never_ordered",
        quickReplyLabel: "मैंने यह ऑर्डर नहीं किया",
        title: "अज्ञात ऑर्डर की सूचना",
        guidanceText:
          "यदि आपने यह पार्सल ऑर्डर नहीं किया है तो तुरंत बताएं ताकि डिलीवरी रोकी जा सके।",
        sampleReplyText: "मैंने यह ऑर्डर नहीं किया है, कृपया डिलीवरी रद्द करें।",
      },
      {
        id: "human_assistance",
        quickReplyLabel: "सहायता टीम से बात करें",
        title: "सहायता प्रतिनिधि से मदद",
        guidanceText:
          "हमारे डिलीवरी सहायता प्रतिनिधि से सीधे बातचीत के लिए अनुरोध करें।",
        sampleReplyText: "कृपया मुझे किसी सहायता प्रतिनिधि से जोड़ें।",
      },
    ],
  },

  hinglish: {
    code: "hinglish",
    nativeLabel: "Hinglish",
    englishName: "Hinglish",
    brandSubtitle: "Delivery Support Chat",
    languageSelectorLabel: "Pasandida bhasha chunein",
    shipmentContextHeading: "Parcel Summary",
    shipmentNotLinkedLabel: "Abhi koi live parcel link nahi hai",
    unavailableTitle: "Customer chat abhi connected nahi hai",
    unavailableDescription:
      "Live parcel details aur messaging abhi yahan available nahi hain. Kripya active delivery link milne ke baad hi message karein.",
    emptyThreadMessage: "Is conversation mein abhi koi message nahi hai.",
    quickRepliesHeading: "Aap apni delivery ke liye kya madad chahte hain?",
    quickRepliesSubheading:
      "Delivery options (live chat shuru hone tak disabled)",
    quickRepliesDisabledNotice:
      "Yeh quick-reply options ka preview hai — live chat active hone tak buttons disabled hain.",
    journeyDetailsToggleLabel: "Har delivery option ki details dekhein",
    composerLabel: "Delivery support ko message likhein",
    composerPlaceholder: "Live messaging abhi connected nahi hai...",
    composerDisabledNotice:
      "Live chat offline hone ke kaaran abhi message bhejna band hai.",
    sendButtonLabel: "Send",
    roleLabels: {
      customer: "Aap",
      assistant: "ParcelResQ Assistant",
      operator: "Support Team",
      system: "Delivery Update",
    },
    stateLabels: {
      sending: "Bhej rahe hain",
      sent: "Bheja gaya",
      failed: "Nahi bheja gaya",
      received: "Prapt",
      persisted: "Save hua",
      accepted: "Submit hua",
      delivered: "Pahuncha",
      read: "Dekha gaya",
    },
    privacyNotice:
      "Updates band karne ke liye STOP likhein. Yahan kabhi bhi bank PIN ya password share na karein.",
    journeys: [
      {
        id: "confirm_delivery",
        quickReplyLabel: "Haan, delivery chahiye",
        title: "Delivery confirm karein",
        guidanceText:
          "Batayein ki aap agle delivery attempt par parcel receive karne ke liye available hain.",
        sampleReplyText: "Haan, mujhe yeh parcel agle attempt mein chahiye.",
      },
      {
        id: "reschedule_date",
        quickReplyLabel: "Doosri delivery date chahiye",
        title: "Delivery date change karein",
        guidanceText:
          "Sunday ko chhodkar agle 3 din ki date aur morning, afternoon ya evening slot chunein.",
        sampleReplyText:
          "Kripya meri delivery kal afternoon slot mein schedule karein.",
      },
      {
        id: "correct_address",
        quickReplyLabel: "Address update karein",
        title: "Sahi delivery address dein",
        guidanceText:
          "Apna house/flat number, paas ka landmark aur 6-digit pincode share karein.",
        sampleReplyText:
          "Mujhe apna house number, nearby landmark aur pincode update karna hai.",
      },
      {
        id: "cod_not_ready",
        quickReplyLabel: "Cash on Delivery ready nahi hai",
        title: "COD payment option",
        guidanceText:
          "Available hone par online payment option maangein ya naya delivery day batayein.",
        sampleReplyText:
          "Abhi cash ready nahi hai, mujhe online pay karna hai ya reschedule karna hai.",
      },
      {
        id: "opt_out",
        quickReplyLabel: "Messages band karein (STOP)",
        title: "Opt out karein (STOP)",
        guidanceText:
          "Agar aap is number par delivery updates nahi chahte, toh STOP reply karein.",
        sampleReplyText: "STOP",
      },
      {
        id: "never_ordered",
        quickReplyLabel: "Maine order nahi kiya",
        title: "Galat ya unknown order",
        guidanceText:
          "Agar aapne yeh parcel order nahi kiya hai toh turant batayein taaki delivery cancel ho sake.",
        sampleReplyText: "Maine yeh order nahi kiya hai, kripya delivery cancel karein.",
      },
      {
        id: "human_assistance",
        quickReplyLabel: "Support team se baat karein",
        title: "Support specialist se madad",
        guidanceText:
          "Kisi human support representative se apni delivery check karwane ke liye request karein.",
        sampleReplyText: "Please mujhe support team se connect karein.",
      },
    ],
  },

  ta: {
    code: "ta",
    nativeLabel: "தமிழ்",
    englishName: "Tamil",
    brandSubtitle: "டெலிவரி உதவி உரையாடல்",
    languageSelectorLabel: "மொழியைத் தேர்ந்தெடுக்கவும்",
    shipmentContextHeading: "பார்சல் சுருக்கம்",
    shipmentNotLinkedLabel: "தற்போது நேரடி பார்சல் இணைக்கப்படவில்லை",
    unavailableTitle: "வாடிக்கையாளர் உரையாடல் இன்னும் இணைக்கப்படவில்லை",
    unavailableDescription:
      "நேரடி பார்சல் விவரங்களும் செய்தி வசதியும் தற்போது இங்கே கிடைக்கவில்லை. அதிகாரப்பூர்வ டெலிவரி இணைப்பு கிடைத்ததும் தொடரவும்.",
    emptyThreadMessage: "இந்த உரையாடலில் இன்னும் செய்திகள் இல்லை.",
    quickRepliesHeading: "உங்கள் டெலிவரியில் நாங்கள் எப்படி உதவலாம்?",
    quickRepliesSubheading:
      "கிடைக்கும் டெலிவரி விருப்பங்கள் (நேரடி உரையாடல் இணையும் வரை முடக்கப்பட்டுள்ளன)",
    quickRepliesDisabledNotice:
      "விரைவு பதில் விருப்பங்களின் முன்னோட்டம் — நேரடி வசதி செயல்படும் வரை பொத்தான்கள் முடக்கப்பட்டுள்ளன.",
    journeyDetailsToggleLabel: "ஒவ்வொரு டெலிவரி விருப்பத்தின் விவரங்களைக் காண்க",
    composerLabel: "டெலிவரி உதவிக்கு செய்தி எழுதவும்",
    composerPlaceholder: "நேரடி செய்தி வசதி இன்னும் இணைக்கப்படவில்லை...",
    composerDisabledNotice:
      "நேரடி டெலிவரி உரையாடல் இணைப்பில் இல்லாததால் இப்போது செய்தி அனுப்ப முடியாது.",
    sendButtonLabel: "அனுப்பு",
    roleLabels: {
      customer: "நீங்கள்",
      assistant: "ParcelResQ உதவியாளர்",
      operator: "ஆதரவு பிரதிநிதி",
      system: "டெலிவரி தகவல்",
    },
    stateLabels: {
      sending: "அனுப்பப்படுகிறது",
      sent: "அனுப்பப்பட்டது",
      failed: "அனுப்பப்படவில்லை",
      received: "பெறப்பட்டது",
      persisted: "சேமிக்கப்பட்டது",
      accepted: "சமர்ப்பிக்கப்பட்டது",
      delivered: "வழங்கப்பட்டது",
      read: "பார்க்கப்பட்டது",
    },
    privacyNotice:
      "செய்திகளை நிறுத்த STOP எனப் பதிலளிக்கவும். வங்கி PIN அல்லது கடவுச்சொல்லை ஒருபோதும் பகிர வேண்டாம்.",
    journeys: [
      {
        id: "confirm_delivery",
        quickReplyLabel: "டெலிவரி வேண்டும் என உறுதிசெய்",
        title: "டெலிவரியை உறுதிப்படுத்தவும்",
        guidanceText:
          "அடுத்த முயற்சியில் பார்சலைப் பெற நீங்கள் தயாராக உள்ளீர்கள் எனத் தெரிவிக்கவும்.",
        sampleReplyText: "ஆம், அடுத்த முயற்சியில் இந்தப் பார்சலை டெலிவரி செய்யவும்.",
      },
      {
        id: "reschedule_date",
        quickReplyLabel: "வேறொரு டெலிவரி தேதி கேள்",
        title: "புதிய டெலிவரி தேதி விருப்பம்",
        guidanceText:
          "ஞாயிறு தவிர அடுத்த 3 நாட்களுக்குள் காலை, மதியம் அல்லது மாலை நேரத்தைத் தேர்ந்தெடுக்கவும்.",
        sampleReplyText:
          "தயவுசெய்து நாளை மதிய நேரத்திற்கு டெலிவரியை மாற்றவும்.",
      },
      {
        id: "correct_address",
        quickReplyLabel: "முகவரியைச் சரிசெய்",
        title: "சரியான முகவரியைப் பகிரவும்",
        guidanceText:
          "வீடு அல்லது ஃபிளாட் எண், அருகிலுள்ள அடையாளம் மற்றும் 6 இலக்க பின்கோடைப் பகிரவும்.",
        sampleReplyText:
          "எனது வீட்டு எண், அருகிலுள்ள அடையாளம் மற்றும் பின்கோடைப் புதுப்பிக்க வேண்டும்.",
      },
      {
        id: "cod_not_ready",
        quickReplyLabel: "பணம் தயாராக இல்லை (COD)",
        title: "பணம் செலுத்தும் உதவி (COD)",
        guidanceText:
          "கிடைத்தால் ஆன்லைன் கட்டண விருப்பத்தைக் கேட்கவும் அல்லது பணம் தயாராக இருக்கும் நாளைத் தேர்ந்தெடுக்கவும்.",
        sampleReplyText:
          "இப்போது ரொக்கம் தயாராக இல்லை; ஆன்லைனில் செலுத்த அல்லது தேதியை மாற்ற விரும்புகிறேன்.",
      },
      {
        id: "opt_out",
        quickReplyLabel: "செய்திகளை நிறுத்து (STOP)",
        title: "செய்திகளை நிறுத்தவும் (STOP)",
        guidanceText:
          "இந்த எண்ணிற்கு டெலிவரி செய்திகளை நிறுத்த STOP எனப் பதிலளிக்கவும்.",
        sampleReplyText: "STOP",
      },
      {
        id: "never_ordered",
        quickReplyLabel: "நான் இந்த ஆர்டரைச் செய்யவில்லை",
        title: "அறியாத ஆர்டர் புகார்",
        guidanceText:
          "நீங்கள் இந்த பார்சலை ஆர்டர் செய்யவில்லை என்றால் டெலிவரியை ரத்து செய்ய உடனே தெரிவிக்கவும்.",
        sampleReplyText:
          "நான் இந்த ஆர்டரைச் செய்யவில்லை. தயவுசெய்து டெலிவரியை ரத்து செய்யவும்.",
      },
      {
        id: "human_assistance",
        quickReplyLabel: "உதவி குழுவுடன் பேசு",
        title: "நேரடி உதவி பிரதிநிதி",
        guidanceText:
          "உங்கள் டெலிவரியை நேரடியாகச் சரிபார்க்க உதவி பிரதிநிதியின் ஆதரவைக் கோரவும்.",
        sampleReplyText: "தயவுசெய்து உதவி பிரதிநிதியுடன் என்னை இணைக்கவும்.",
      },
    ],
  },
};

export function isSupportedChatLanguage(value: string): value is ChatLanguageCode {
  return value === "en" || value === "hi" || value === "hinglish" || value === "ta";
}

export function getCustomerChatLocale(language: ChatLanguageCode): CustomerChatLocaleCopy {
  return CUSTOMER_CHAT_LOCALES[language];
}
