"""Daily topic, script and scene queries.

Uses OpenRouter (OPENROUTER_API_KEY) when the key is set. Falls back to a built-in bank of
tested scripts per niche and language, so the daily run still works without an LLM key.
Every script: hook in the first 2 seconds, 45-55 seconds spoken, simple words, soft CTA at the end.
Scene queries are short English stock-video search words (stock sites match English best).
"""
import json
import random
import re

import requests

from pipeline import config, runlog, topic_rules

_UA = {"User-Agent": "YASGU/2.0"}

# Built-in fallback scripts. 2 per niche per language. Topic dedupe uses data/used_topics.json.
BUILTIN = {
    "en": {
        "facts": [
            {
                "topic": "Your Brain Runs on Water",
                "script": (
                    "Your brain is mostly water. Yes, really. About seventy-three percent of your brain is water. "
                    "That means even a small drop in hydration can slow your thinking. When you feel foggy in the "
                    "afternoon, it may not be tiredness. It may be thirst. Scientists found that losing just two "
                    "percent of body water can hurt focus and memory. So before you reach for more coffee, drink one "
                    "full glass of water. Then wait ten minutes. Many people feel sharper before the glass is empty. "
                    "Your brain works hard for you all day. Give it the water it needs. "
                    "Follow for one simple fact every day."
                ),
                "scenes": [
                    "person drinking water glass kitchen", "human brain medical scan", "office worker tired desk",
                    "pouring water into glass", "sunlight window glass water", "woman thinking focused window",
                    "clear water close up",
                ],
            },
            {
                "topic": "Why Octopuses Have Three Hearts",
                "script": (
                    "An octopus has three hearts. Two of them pump blood to its gills. The third one pumps blood to "
                    "the rest of its body. But here is the strangest part. That third heart stops beating when the "
                    "octopus swims. So swimming makes an octopus tired very fast. That is why they prefer to crawl "
                    "along the ocean floor. Their blood is blue too, because it uses copper instead of iron to carry "
                    "oxygen. A blue-blooded animal with three hearts and eight arms lives quietly under the sea. "
                    "And we are still learning new things about it. "
                    "Follow for one amazing fact every day."
                ),
                "scenes": [
                    "octopus swimming underwater", "octopus close up ocean floor", "coral reef underwater",
                    "deep blue ocean water", "octopus hiding in rocks", "underwater sea life",
                    "waves on ocean surface",
                ],
            },
        ],
        "motivation": [
            {
                "topic": "Start Before You Feel Ready",
                "script": (
                    "You will never feel fully ready. Read that again. Most people wait for confidence before they "
                    "act. But confidence does not come first. Action comes first. Confidence follows. Think of one "
                    "small thing you have been putting off. Not the biggest goal. Just the first step. Make it so "
                    "small that it feels almost easy. Open the laptop. Write one line. Make one call. When you finish "
                    "that small step, you prove to yourself that you can move. That proof builds courage. And courage "
                    "builds the next step. You do not need a perfect plan. You only need to begin. "
                    "Start today, before you feel ready. Follow for one strong reminder every day."
                ),
                "scenes": [
                    "person writing notebook morning", "sunrise mountain hiker", "person opening laptop desk",
                    "man walking up stairs", "woman smiling confident window", "person tying running shoes",
                    "sunrise city morning",
                ],
            },
            {
                "topic": "Stop Waiting for the Perfect Day",
                "script": (
                    "Today will not be perfect. And that is fine. Many people wait for the right mood, the right "
                    "weather, the right moment. That moment rarely comes. So take the first small action now. Clear "
                    "your desk. Write your top task on paper. Give it ten focused minutes. Ten minutes is small. But "
                    "small progress beats big plans that never start. When you finish, you will feel lighter. You "
                    "will feel in control. One good hour can change the tone of your whole day. You do not need a new "
                    "life. You need one honest start. Close the extra tabs. Take a slow breath. Then begin where you "
                    "are. Follow for one strong reminder every day."
                ),
                "scenes": [
                    "person clearing desk", "hand writing on paper", "sunlight through window desk",
                    "man taking deep breath", "person closing laptop", "clock on wall ticking",
                    "person walking outside morning",
                ],
            },
        ],
        "kids": [
            {
                "topic": "Why the Sky Turns Orange at Sunset",
                "script": (
                    "Look up at the sky tonight. Do you know why it turns orange? Sunlight is made of many colors "
                    "mixed together. During the day, the sky looks blue. That is because the tiny air pieces scatter "
                    "blue light all around us. At sunset, the sun is far away and low. Its light has to travel a long "
                    "path through the air. The blue light gets scattered away before it reaches you. The red and "
                    "orange colors stay. So the sky glows orange and pink. Next time you see a sunset, remember this "
                    "little magic trick of nature. Ask a grown-up to watch it with you. "
                    "Follow for one fun science fact every day."
                ),
                "scenes": [
                    "orange sunset sky clouds", "sunset over ocean", "blue sky white clouds daytime",
                    "sun rays through trees", "children looking at sky", "family walking park sunset",
                    "golden hour clouds",
                ],
            },
            {
                "topic": "Why Penguins Huddle Together",
                "script": (
                    "Penguins live in one of the coldest places on Earth. How do they stay warm? They hug. Thousands "
                    "of penguins stand close together in a big group. This is called huddling. They share body heat "
                    "with each other. Birds on the outside get cold, so they slowly move to the warm middle. The ones "
                    "inside move out to take a turn in the cold wind. It is like a team sharing a blanket. They also "
                    "have thick feathers and a layer of fat to keep warm. And they slide on their bellies over the ice "
                    "because it is faster than walking. Nature has clever tricks. "
                    "Follow for one fun science fact every day."
                ),
                "scenes": [
                    "penguins colony snow", "penguin close up ice", "penguins walking snow",
                    "penguin sliding on ice", "snow wind arctic", "penguins huddled together",
                    "penguin swimming water",
                ],
            },
        ],
        "horror": [
            {
                "topic": "The Last Bus at Midnight",
                "script": (
                    "The last bus came at midnight. I was the only one on it. The driver did not look at me. He just "
                    "kept his eyes on the road. The bus stopped in a street where no one lived. The doors opened. No "
                    "one got on. The doors closed again. Then my phone rang. It was my friend. She said, come home "
                    "now. When I looked up, the driver was gone. The bus was parked in front of my house. My house "
                    "was far away. To this day, I do not remember how I got home. And I never take the last bus "
                    "again. Follow for one short scare every day."
                ),
                "scenes": [
                    "empty bus night interior", "bus stop street night", "headlights fog road night",
                    "dark street lamp night", "phone ringing dark room", "empty bus seat window",
                    "house front door night",
                ],
            },
            {
                "topic": "The Knock on the Empty Apartment",
                "script": (
                    "My neighbor moved out last week. The apartment next door is empty. I know this for a fact. I "
                    "watched the movers take everything away. But last night, at three in the morning, someone knocked "
                    "on my door. Three slow knocks. I looked through the peephole. Nobody was there. I went back to "
                    "bed. Then the knocking started again. This time it came from inside the empty apartment. I did "
                    "not sleep after that. In the morning, I told the manager. He opened the door and switched on the "
                    "light. The rooms were bare. Only one thing was left. A child's toy on the floor was still moving. "
                    "Follow for one short scare every day."
                ),
                "scenes": [
                    "empty apartment room", "apartment hallway night", "door peephole view",
                    "hand knocking door", "dark bedroom night", "door opening empty room",
                    "dim hallway light flicker",
                ],
            },
        ],
        "money": [
            {
                "topic": "The 24-Hour Rule Before You Buy",
                "script": (
                    "Before you buy something you did not plan to buy, wait twenty-four hours. That is the whole "
                    "rule. Most purchases happen because of a feeling. You see a sale. You feel a rush. You tap pay. "
                    "Then the feeling fades, and the thing sits on your shelf. The twenty-four hour rule breaks that "
                    "rush. If you still want the item tomorrow, and you still have the money, you can buy it. But "
                    "many times, you will not. That is money kept in your pocket. Do this with shopping, with "
                    "gadgets, with apps. Write the item on your phone. Set a reminder for tomorrow. Then walk away. "
                    "You will spend less and keep more. Follow for one smart money tip every day."
                ),
                "scenes": [
                    "person shopping online phone", "credit card payment close up", "shopping bags close up",
                    "person typing phone note", "man walking away from store", "wallet cash coins",
                    "clock time passing",
                ],
            },
            {
                "topic": "Pay Yourself First",
                "script": (
                    "When your money comes in, the first person you pay should be you. Not the landlord. Not the "
                    "shops. You. Every time you get paid, move a small part into savings before you spend anything. "
                    "Start with ten percent if you can. If ten is too much, start with five. The number matters less "
                    "than the habit. Money that stays in your spending account always finds a way out. Money that "
                    "moves to savings quietly grows. A hundred every month becomes real money over a year. You do not "
                    "need a big salary to build savings. You need one automatic step. Set the transfer for payday. "
                    "Then let it run each month. Follow for one smart money tip every day."
                ),
                "scenes": [
                    "person checking banking app phone", "coins jar savings", "man counting money happy",
                    "bank card laptop online banking", "piggy bank savings", "calendar marking payday",
                    "coins growing plant money",
                ],
            },
        ],
    },
    "hi": {
        "facts": [
            {
                "topic": "दिमाग को पानी चाहिए",
                "script": (
                    "आपका दिमाग ज़्यादातर पानी से बना है। जी हाँ, सच में। लगभग तिहत्तर प्रतिशत दिमाग पानी है। यानी पानी "
                    "की छोटी सी कमी भी आपकी सोच को धीमा कर सकती है। दोपहर में जब आप उलझन महसूस करते हैं, तो वह थकान नहीं "
                    "हो सकती। वह प्यास हो सकती है। शोध बताते हैं कि शरीर का सिर्फ़ दो प्रतिशत पानी कम होने पर ध्यान और याद "
                    "कमज़ोर हो जाते हैं। इसलिए अगली कॉफ़ी से पहले एक गिलास सादा पानी पिएँ। फिर दस मिनट रुकें। कई लोगों को "
                    "तुरंत फ़र्क़ महसूस होता है। आपका दिमाग दिन भर आपके लिए मेहनत करता है। उसे पानी दीजिए। रोज़ एक आसान "
                    "तथ्य के लिए फ़ॉलो करें।"
                ),
                "scenes": [
                    "person drinking water glass kitchen", "human brain medical scan", "office worker tired desk",
                    "pouring water into glass", "sunlight window glass water", "woman thinking focused window",
                    "clear water close up",
                ],
            },
            {
                "topic": "ऑक्टोपस के तीन दिल",
                "script": (
                    "ऑक्टोपस के तीन दिल होते हैं। दो दिल उसके गिल्स तक खून पहुँचाते हैं। तीसरा दिल बाकी शरीर में खून "
                    "भेजता है। लेकिन सबसे अजीब बात यह है। तीसरा दिल तब रुक जाता है जब ऑक्टोपस तैरता है। इसलिए तैरने से "
                    "ऑक्टोपस जल्दी थक जाता है। इसी वजह से वह समुद्र की ज़मीन पर रेंगना पसंद करता है। उसका खून नीला होता है, "
                    "क्योंकि उसमें लोहे की जगह तांबा होता है। तीन दिल और आठ भुजाओं वाला यह जीव समुद्र में चुपचाप रहता है। "
                    "वैज्ञानिक आज भी इसके बारे में नई बातें सीख रहे हैं। रोज़ एक अद्भुत तथ्य के लिए फ़ॉलो करें।"
                ),
                "scenes": [
                    "octopus swimming underwater", "octopus close up ocean floor", "coral reef underwater",
                    "deep blue ocean water", "octopus hiding in rocks", "underwater sea life",
                    "waves on ocean surface",
                ],
            },
        ],
        "motivation": [
            {
                "topic": "तैयार होने का इंतज़ार मत करो",
                "script": (
                    "आप कभी पूरी तरह तैयार महसूस नहीं करेंगे। इसे फिर से पढ़िए। ज़्यादातर लोग काम शुरू करने से पहले "
                    "आत्मविश्वास का इंतज़ार करते हैं। लेकिन आत्मविश्वास पहले नहीं आता। पहले काम आता है। आत्मविश्वास उसके "
                    "पीछे आता है। सोचिए, एक छोटा काम जिसे आप टाल रहे हैं। सबसे बड़ा लक्ष्य नहीं। सिर्फ़ पहला कदम। उसे इतना "
                    "छोटा बनाइए कि वह आसान लगे। लैपटॉप खोलिए। एक लाइन लिखिए। एक कॉल कीजिए। जब आप वह छोटा कदम पूरा करते हैं, "
                    "तो आप खुद को साबित करते हैं कि आप आगे बढ़ सकते हैं। यही हिम्मत अगला कदम बनाती है। पूरी योजना की ज़रूरत "
                    "नहीं। बस शुरुआत कीजिए। आज ही शुरू करें। रोज़ एक मज़बूत याद के लिए फ़ॉलो करें।"
                ),
                "scenes": [
                    "person writing notebook morning", "sunrise mountain hiker", "person opening laptop desk",
                    "man walking up stairs", "woman smiling confident window", "person tying running shoes",
                    "sunrise city morning",
                ],
            },
            {
                "topic": "सही दिन का इंतज़ार छोड़िए",
                "script": (
                    "आज का दिन परफ़ेक्ट नहीं होगा। और यह ठीक है। कई लोग सही मूड, सही मौसम और सही समय का इंतज़ार करते हैं। "
                    "वह समय शायद ही आता है। इसलिए अभी एक छोटा कदम उठाइए। मेज़ साफ़ कीजिए। अपना सबसे ज़रूरी काम कागज़ पर "
                    "लिखिए। उसे दस मिनट का समय दीजिए। दस मिनट बहुत कम हैं। लेकिन छोटी प्रगति उन बड़ी योजनाओं से बेहतर है जो "
                    "कभी शुरू नहीं होतीं। काम पूरा होने पर आप हल्का महसूस करेंगे। आपको नया जीवन नहीं चाहिए। आपको एक "
                    "ईमानदार शुरुआत चाहिए। फ़ालतू टैब बंद कीजिए। एक गहरी साँस लीजिए। और जहाँ हैं, वहीं से शुरू कीजिए। रोज़ एक "
                    "मज़बूत याद के लिए फ़ॉलो करें।"
                ),
                "scenes": [
                    "person clearing desk", "hand writing on paper", "sunlight through window desk",
                    "man taking deep breath", "person closing laptop", "clock on wall ticking",
                    "person walking outside morning",
                ],
            },
        ],
        "kids": [
            {
                "topic": "आसमान शाम को नारंगी क्यों होता है",
                "script": (
                    "आज शाम आसमान की तरफ़ देखिए। क्या आप जानते हैं कि वह नारंगी क्यों हो जाता है? धूप में कई रंग मिले "
                    "होते हैं। दिन में आसमान नीला दिखता है। क्यों? क्योंकि हवा के छोटे कण नीली रोशनी को चारों तरफ़ फैला "
                    "देते हैं। शाम को सूरज दूर और नीचे होता है। उसकी रोशनी को हवा में लंबा रास्ता तय करना पड़ता है। नीली "
                    "रोशनी रास्ते में ही बिखर जाती है। लाल और नारंगी रंग बच जाते हैं। इसलिए आसमान नारंगी और गुलाबी चमकता "
                    "है। अगली बार शाम को यह जादू ज़रूर याद रखिए। किसी बड़े के साथ बैठकर शाम देखिए। रोज़ एक मज़ेदार विज्ञान "
                    "तथ्य के लिए फ़ॉलो करें।"
                ),
                "scenes": [
                    "orange sunset sky clouds", "sunset over ocean", "blue sky white clouds daytime",
                    "sun rays through trees", "children looking at sky", "family walking park sunset",
                    "golden hour clouds",
                ],
            },
            {
                "topic": "पेंगुइन ठंड में गले क्यों लगते हैं",
                "script": (
                    "पेंगुइन दुनिया की सबसे ठंडी जगहों में रहते हैं। वे गर्म कैसे रहते हैं? वे एक-दूसरे को गले लगाते हैं। "
                    "हज़ारों पेंगुइन एक बड़े समूह में पास-पास खड़े होते हैं। इसे हडलिंग कहते हैं। वे अपनी शरीर की गर्मी "
                    "एक-दूसरे को देते हैं। बाहर वाले पेंगुइन को ठंड लगती है, इसलिए वे धीरे-धीरे गर्म बीच में आ जाते हैं। "
                    "अंदर वाले बाहर जाकर ठंडी हवा में अपनी बारी निभाते हैं। यह ऐसा है जैसे टीम मिलकर एक कंबल बाँट रही हो। "
                    "उनके पास मोटे पंख और चर्बी की परत भी होती है। और वे बर्फ़ पर पेट के बल फिसलते हैं, क्योंकि यह चलने से "
                    "तेज़ है। प्रकृति के पास कमाल के तरीके हैं। रोज़ एक मज़ेदार विज्ञान तथ्य के लिए फ़ॉलो करें।"
                ),
                "scenes": [
                    "penguins colony snow", "penguin close up ice", "penguins walking snow",
                    "penguin sliding on ice", "snow wind arctic", "penguins huddled together",
                    "penguin swimming water",
                ],
            },
        ],
        "horror": [
            {
                "topic": "आख़िरी बस आधी रात को",
                "script": (
                    "आख़िरी बस आधी रात को आई। बस में सिर्फ़ मैं था। ड्राइवर ने मेरी तरफ़ नहीं देखा। वह बस सड़क पर चलता "
                    "रहा। बस उस गली में रुकी जहाँ कोई नहीं रहता था। दरवाज़े खुले। कोई चढ़ा नहीं। दरवाज़े फिर बंद हो गए। तभी "
                    "मेरा फ़ोन बजा। मेरी दोस्त थी। उसने कहा, अभी घर आ जाओ। जब मैंने ऊपर देखा, तो ड्राइवर गायब था। बस मेरे "
                    "घर के सामने खड़ी थी। मेरा घर बहुत दूर था। आज तक मुझे याद नहीं कि मैं घर कैसे पहुँचा। और अब मैं कभी "
                    "आख़िरी बस नहीं लेता। रोज़ एक छोटी डरावनी कहानी के लिए फ़ॉलो करें।"
                ),
                "scenes": [
                    "empty bus night interior", "bus stop street night", "headlights fog road night",
                    "dark street lamp night", "phone ringing dark room", "empty bus seat window",
                    "house front door night",
                ],
            },
            {
                "topic": "खाली फ़्लैट पर दस्तक",
                "script": (
                    "मेरा पड़ोसी पिछले हफ़्ते शिफ़्ट हो गया। अगला फ़्लैट खाली है। यह बात मुझे पक्की तरह पता है। मैंने "
                    "मज़दूरों को सब सामान ले जाते देखा था। लेकिन कल रात, तीन बजे, किसी ने मेरे दरवाज़े पर दस्तक दी। तीन धीमी "
                    "दस्तकें। मैंने पीफ़होल से देखा। बाहर कोई नहीं था। मैं वापस बिस्तर पर लेट गया। तभी दस्तक फिर शुरू हुई। "
                    "इस बार आवाज़ खाली फ़्लैट के अंदर से आ रही थी। उसके बाद मैं सो नहीं पाया। सुबह मैंने मैनेजर को बताया। "
                    "उसने दरवाज़ा खोला और लाइट जलाई। कमरे खाली थे। सिर्फ़ एक चीज़ बची थी। फ़र्श पर पड़ा एक बच्चे का खिलौना "
                    "अब भी हिल रहा था। रोज़ एक छोटी डरावनी कहानी के लिए फ़ॉलो करें।"
                ),
                "scenes": [
                    "empty apartment room", "apartment hallway night", "door peephole view",
                    "hand knocking door", "dark bedroom night", "door opening empty room",
                    "dim hallway light flicker",
                ],
            },
        ],
        "money": [
            {
                "topic": "ख़रीदने से पहले 24 घंटे रुकिए",
                "script": (
                    "जो चीज़ आपने ख़रीदने की योजना नहीं बनाई थी, उसे ख़रीदने से पहले चौबीस घंटे रुकिए। पूरा नियम यही है। "
                    "ज़्यादातर ख़रीदारी एक भावना में होती है। आपको सेल दिखती है। मन खुश होता है। आप पे कर देते हैं। फिर "
                    "भावना शांत होती है, और चीज़ अलमारी में पड़ी रहती है। चौबीस घंटे का नियम उस जल्दबाज़ी को तोड़ता है। अगर "
                    "कल भी आपको वह चीज़ चाहिए और पैसे बचे हैं, तो ख़रीद लीजिए। लेकिन कई बार ऐसा नहीं होता। यह पैसा आपकी "
                    "जेब में बच जाता है। यह नियम शॉपिंग, गैजेट्स और ऐप्स पर आज़माइए। चीज़ का नाम फ़ोन में लिखिए। कल के लिए "
                    "रिमाइंडर लगाइए। और वापस मुड़ जाइए। आप कम ख़र्च करेंगे और ज़्यादा बचाएँगे। रोज़ एक समझदार पैसों की टिप के "
                    "लिए फ़ॉलो करें।"
                ),
                "scenes": [
                    "person shopping online phone", "credit card payment close up", "shopping bags close up",
                    "person typing phone note", "man walking away from store", "wallet cash coins",
                    "clock time passing",
                ],
            },
            {
                "topic": "सबसे पहले खुद को पैसे दीजिए",
                "script": (
                    "जब आपके पास पैसा आए, तो सबसे पहले आपको खुद को पैसे देने चाहिए। मकान मालिक को नहीं। दुकानों को नहीं। "
                    "खुद को। हर बार तनख़्वाह मिलने पर, कुछ हिस्सा ख़र्च करने से पहले बचत में डालिए। हो सके तो दस प्रतिशत से "
                    "शुरू कीजिए। अगर दस ज़्यादा है, तो पाँच से शुरू कीजिए। रकम से ज़्यादा आदत मायने रखती है। ख़र्च वाले खाते "
                    "में पड़ा पैसा रास्ता खोज ही लेता है। बचत में गया पैसा चुपचाप बढ़ता है। हर महीने सौ रुपये साल भर में असली "
                    "पैसा बनते हैं। बचत के लिए बड़ी तनख़्वाह नहीं चाहिए। एक अपनेआप होने वाला कदम चाहिए। तनख़्वाह वाले दिन "
                    "ट्रांसफ़र सेट कीजिए। और हर महीने उसे चलने दीजिए। रोज़ एक समझदार पैसों की टिप के लिए फ़ॉलो करें।"
                ),
                "scenes": [
                    "person checking banking app phone", "coins jar savings", "man counting money happy",
                    "bank card laptop online banking", "piggy bank savings", "calendar marking payday",
                    "coins growing plant money",
                ],
            },
        ],
    },
}


def _norm(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _parse_json(content):
    text = str(content or "").strip()
    text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except ValueError:
        pass
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except ValueError:
            return None
    return None


def _valid(data, language):
    if not isinstance(data, dict):
        return False
    topic = _norm(data.get("topic"))
    script = _norm(data.get("script"))
    scenes = data.get("scenes")
    if not topic or len(topic) > 80 or not script:
        return False
    words = len(script.split())
    if not (65 <= words <= 190):
        return False
    if not isinstance(scenes, list) or not (3 <= len(scenes) <= 12):
        return False
    if not all(isinstance(s, str) and s.strip() for s in scenes):
        return False
    return True


def _llm_script(niche, language, used_topics):
    key = config.env("OPENROUTER_API_KEY").strip()
    if not key:
        return None
    cfg = config.load()
    llm = cfg.get("llm", {})
    url = llm.get("openrouter_url") or "https://openrouter.ai/api/v1/chat/completions"
    model = config.env("OPENROUTER_MODEL").strip() or llm.get("model") or "openrouter/free"
    if model != "openrouter/free" and not model.endswith(":free"):
        model = "openrouter/free"
    lang_name = "Hindi (Devanagari script)" if language == "hi" else "English"
    rules = "\n".join("- " + r for r in topic_rules.script_rules(niche))
    prompt = (
        "You write short, realistic YouTube Shorts scripts.\n"
        f"Niche: {niche}\nLanguage of topic and script: {lang_name}\n"
        f"Channel: {cfg.get('channel_name', 'awesomecontents')}\n"
        "Rules:\n"
        "- Hook in the first 2 seconds: one strong short sentence.\n"
        "- Total spoken length 45 to 55 seconds (about 100 to 125 words for English, 95 to 120 words for Hindi).\n"
        "- Simple common words. Short sentences. One clear idea.\n"
        "- True and safe facts only. No drama, no violence, no medical or financial promises.\n"
        "- End with one soft call to action: follow for one video every day.\n"
        f"{rules}\n"
        "- Pick a fresh topic. Do NOT repeat any topic in this list: " + json.dumps(used_topics[-80:], ensure_ascii=False) + "\n"
        "- Also give 6 to 8 short English stock-video search queries (2-4 words, concrete visual things: "
        "'person drinking water glass kitchen'). They must match the script in order. Real stock video sites "
        "search in English.\n"
        "- The topic must be plain text (no hashtags), maximum 6 words.\n\n"
        "Return ONLY this JSON object, no other text:\n"
        '{"topic": "...", "script": "...", "scenes": ["...", "..."]}'
    )
    try:
        r = requests.post(
            url,
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", **_UA},
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": "You return only valid JSON."},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.8,
                "max_tokens": 900,
            },
            timeout=90,
        )
        r.raise_for_status()
        content = r.json()["choices"][0]["message"]["content"]
        data = _parse_json(content)
        if not _valid(data, language):
            runlog.log("llm_script_invalid", niche=niche, language=language, preview=str(content)[:120])
            return None
        scenes = [_norm(s) for s in data["scenes"]][:8]
        return {"topic": _norm(data["topic"])[:70], "script": _norm(data["script"]), "scenes": scenes, "model": model}
    except Exception as e:  # network or key problem: use the built-in bank
        runlog.log("llm_script_failed", niche=niche, language=language, error=f"{type(e).__name__}: {str(e)[:200]}")
        return None


def builtin_script(niche, language, rng=None):
    bank = BUILTIN.get(language) or BUILTIN["en"]
    options = bank.get(niche) or []
    if not options:
        raise ValueError(f"No built-in script for niche '{niche}' and language '{language}'")
    unused = [o for o in options if not topic_rules.topic_used(o["topic"])]
    rng = rng or random.Random()
    pick = rng.choice(unused or options)
    return {"topic": pick["topic"], "script": _norm(pick["script"]), "scenes": list(pick["scenes"]), "model": "builtin"}


def get_daily_script(niche, language, use_llm=True, rng=None):
    """Return {topic, script, scenes, source, niche, language}. Marks the topic as used only after success."""
    used = topic_rules.load_used()
    data = None
    source = "builtin"
    if use_llm:
        data = _llm_script(niche, language, used)
        if data:
            source = "openrouter"
    if not data:
        data = builtin_script(niche, language, rng=rng)
    result = {
        "topic": data["topic"],
        "script": data["script"],
        "scenes": data["scenes"],
        "source": source,
        "model": data.get("model"),
        "niche": niche,
        "language": language,
    }
    runlog.log(
        "script_ready", niche=niche, language=language, topic=result["topic"], source=source,
        words=len(result["script"].split()), scenes=len(result["scenes"]),
    )
    return result
