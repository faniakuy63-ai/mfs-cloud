"""选题与脚本生成（纯本地、免费、可离线）。

原则：
1. 只用本地主题库 + 公有领域经文（verses.json），不调用任何在线模型；
2. 30 条之间不重复：同一天内主题、经文、钩子组合互不相同；近 14 天用过的组合会被避开；
3. 经文出处来自经文库原文，不自己编写经文；
4. 西语为自然的墨西哥西语口播风格，中文是逐段翻译，方便你审核。
"""

from __future__ import annotations

import hashlib
import json
import random
import re
from functools import lru_cache
from datetime import datetime, timedelta
from typing import Any

from . import config, db, verses

# ------------------------------------------------------------------ 主题库

TOPICS: dict[str, list[tuple[str, str, str]]] = {
    # (西语主题, 中文主题, 画面提示)
    "A": [
        ("Oración de la mañana para empezar con Dios", "清晨第一件事：把今天交给神",
         "amanecer cálido entrando por la ventana de una casa sencilla, taza de café humeante, manos entrelazadas"),
        ("Oración antes de dormir para descansar en paz", "睡前祷告：把担心交给神再睡",
         "habitación en penumbra, lámpara cálida, Biblia abierta sobre la cama, silencio nocturno"),
        ("Gracias a Dios por un nuevo día", "为新的每一天感恩",
         "luz dorada de la mañana sobre una mesa familiar, pan y café, cortina moviéndose"),
        ("Oración corta para cuando sientes ansiedad", "焦虑时的短祷告",
         "persona respirando profundo junto a una ventana, luz suave, manos sobre el pecho"),
        ("Pide protección para tu familia hoy", "为家人的平安祈求保护",
         "familia latina tomada de la mano en sala de casa, luz cálida de tarde"),
        ("Oración de 1 minuto antes de salir a trabajar", "出门上班前的一分钟祷告",
         "persona con mochila junto a la puerta, luz de mañana, llaves en la mano"),
        ("Entrega tus planes a Dios esta mañana", "把今天的计划交托给神",
         "cuaderno con lista escrita a mano, café, luz de amanecer sobre la mesa"),
        ("Oración para pedir sabiduría en las decisiones", "做决定前求智慧",
         "persona pensativa frente a una ventana con ciudad al fondo, tonos cálidos"),
        ("Descansa en Dios cuando todo pesa", "疲惫时在神里得安息",
         "sillón junto a ventana con manta tejida, Biblia en el regazo, luz tibia"),
        ("Oración de gratitud antes de comer", "饭前感恩祷告",
         "mesa mexicana con comida casera, manos tomadas alrededor, luz de mediodía"),
        ("Empieza el día con fe, no con miedo", "用信心而不是恐惧开始一天",
         "persona abriendo cortinas, luz entrando a chorro, polvo dorado en el aire"),
        ("Oración por un corazón agradecido", "求一颗感恩的心",
         "manos sosteniendo una taza, cuaderno de gratitud, luz suave de tarde"),
    ],
    "B": [
        ("Dios está contigo en medio de la tormenta", "风暴中神仍与你同在",
         "persona mirando lluvia por la ventana, luz gris azulada, café caliente"),
        ("Cuando sientes que ya no puedes más", "撑不下去的时候",
         "persona sentada en el suelo abrazando las rodillas, luz tenue, tono íntimo"),
        ("Cómo perdonar cuando te han herido", "被伤害后怎么饶恕",
         "dos manos sosteniendo una carta arrugada, luz cálida, fondo desenfocado"),
        ("Hay esperanza para tu familia", "你的家庭仍有盼望",
         "familia latina reunida en cocina, risas, luz de tarde"),
        ("Dios escucha tu oración de madrugada", "凌晨的祷告祂听见了",
         "ventana nocturna, luz de lámpara, persona de rodillas junto a la cama"),
        ("No estás solo en tu dolor", "你的痛不是一个人扛",
         "persona abrazada por otra, hombro amigo, luz suave de atardecer"),
        ("Un mensaje de ánimo para tu corazón cansado", "给疲倦的心一句鼓励",
         "manos con taza de té, manta, luz de ventana"),
        ("Cómo soltar el rencor y dormir en paz", "放下怨恨才能睡好",
         "persona cerrando un cuaderno viejo, luz de luna por la ventana"),
        ("Dios puede restaurar lo que se rompió", "破碎的关系可以被修复",
         "plato de barro reparado con oro, mesa de madera, luz cálida"),
        ("Cuando la respuesta es 'espera'", "当神的回答是「再等等」",
         "reloj de pared, luz de tarde, persona esperando junto a ventana"),
        ("Una oración por quien te hizo daño", "为伤害你的人祷告",
         "persona orando con los ojos cerrados, luz suave, fondo neutro"),
        ("Vuelve a empezar sin cargar el pasado", "放下过去重新开始",
         "persona caminando hacia la puerta abierta, luz entrando, polvo dorado"),
    ],
    "C": [
        ("La historia de Jesús en 60 segundos", "60 秒讲完耶稣的一生",
         "paisaje de Israel antiguo, caminos de tierra, luz dorada de desierto"),
        ("Jesús calma la tormenta", "耶稣平静风浪",
         "barca de madera en mar agitado, cielo oscuro partido por luz"),
        ("El llamado de los primeros discípulos", "第一批门徒的呼召",
         "redes de pesca en la orilla, amanecer sobre lago, siluetas"),
        ("La parábola del hijo pródigo", "浪子回头的比喻",
         "camino polvoriento al atardecer, padre esperando en la puerta"),
        ("Jesús y la mujer junto al pozo", "耶稣与井边的妇人",
         "pozo de piedra antiguo, luz de mediodía, polvo en el aire"),
        ("La resurrección de Lázaro", "拉撒路复活",
         "cueva de piedra, luz entrando, figuras con túnicas"),
        ("El Sermón del Monte", "登山宝训",
         "colina con multitud escuchando, luz de tarde, cielo amplio"),
        ("Pedro camina sobre el agua", "彼得在水面上行走",
         "lago en calma al amanecer, barca lejana, niebla suave"),
        ("Jesús lava los pies a sus discípulos", "耶稣为门徒洗脚",
         "mesa baja, jarrón de agua y toalla de lino, luz de vela"),
        ("La última cena, explicada en 1 minuto", "一分钟讲清最后的晚餐",
         "sala de piedra con mesa larga, pan y copas, luz cálida de velas"),
        ("El buen samaritano", "好撒玛利亚人",
         "camino de Jerusalén, hombre ayudando a otro, luz de tarde"),
        ("Pentecostés: el Espíritu llega", "五旬节：圣灵降临",
         "sala con llamas de luz sobre las cabezas, tonos ámbar"),
    ],
    "D": [
        ("Un milagro que cambió una vida", "一个改变生命的奇迹",
         "manos sosteniendo una vela encendida en cuarto oscuro, luz cálida"),
        ("Fe del tamaño de una semilla", "芥菜种一样的信心",
         "semilla en palma de la mano, luz de mañana, fondo de tierra"),
        ("Dios sigue haciendo milagros hoy", "神今天仍在行奇事",
         "amanecer sobre montañas, niebla dorada, silueta en oración"),
        ("La fe que mueve montañas", "移山的信心",
         "montaña al amanecer, luz entrando entre nubes, escala amplia"),
        ("Cómo nace la salvación", "救恩是怎么来的",
         "cruz de madera con luz de atardecer, campo abierto"),
        ("Gracia: el regalo que no merecemos", "恩典：不配得的礼物",
         "manos recibiendo un regalo envuelto en tela, luz cálida"),
        ("Cuando Dios dice 'todavía no'", "当神说「还不是时候」",
         "puerta cerrada con luz filtrándose, persona esperando"),
        ("Una oración de fe por sanidad", "为医治的信心祷告",
         "manos sobre un pañuelo blanco, luz suave, tono íntimo"),
        ("El poder de la oración constante", "恒切祷告的力量",
         "rodillas sobre madera, Biblia abierta, luz de amanecer"),
        ("Cree aunque no veas el resultado", "未见结果仍然相信",
         "ventana empañada, luz difusa, taza de café"),
        ("La fe de la mujer que tocó su manto", "摸祂衣裳繸子之人的信",
         "multitud desenfocada, mano extendida, luz cálida"),
        ("Redención: volver a casa", "救赎：回家",
         "camino de tierra hacia casa con luz encendida al atardecer"),
    ],
    "E": [
        ("Una bendición para tu familia hoy", "今天为你的家祝福",
         "familia latina en sala, abuela y nietos, luz cálida de tarde"),
        ("Oración por los hijos", "为儿女祷告",
         "madre orando junto a cuna, luz suave, tono íntimo"),
        ("Cómo criar hijos con fe", "用信仰养育孩子",
         "padre leyendo Biblia a hijos en sofá, luz de lámpara"),
        ("Un hogar donde hay paz", "一个有平安的家",
         "comedor familiar con flores, luz de mañana, mesa puesta"),
        ("Gracias por la familia que tengo", "为我拥有的家人感恩",
         "álbum de fotos familiares sobre mesa de madera, luz cálida"),
        ("Oración por el matrimonio", "为婚姻祷告",
         "pareja de manos entrelazadas con anillos, luz de atardecer"),
        ("Bendición para la mesa de tu casa", "为你家餐桌祝福",
         "mesa con pan, frutas y velas, manos alrededor"),
        ("Cuando la familia está lejos", "家人不在身边的时候",
         "persona con teléfono junto a ventana nocturna, luz de lámpara"),
        ("Perdón entre hermanos", "手足之间的和好",
         "dos hermanos abrazándose en patio, luz de tarde"),
        ("Oración por los abuelos", "为祖父母祷告",
         "abuela tejiendo, nieto a su lado, luz de ventana"),
        ("Un detalle de amor cambia un día", "一个小举动能改变一天",
         "nota escrita a mano junto a flores, luz de mañana"),
        ("La promesa de Dios para tu casa", "神对你家的应许",
         "casa sencilla con luz encendida al anochecer, cielo naranja"),
    ],
}

HOOKS: dict[str, list[str]] = {
    "A": [
        "Antes de tocar el teléfono, haz esta oración de un minuto.",
        "Si hoy te levantaste cansado, esto es para ti.",
        "Muchos empiezan el día con prisa; tú puedes empezar con Dios.",
        "Repite esto en voz baja y mira cómo cambia tu mañana.",
        "No necesitas una hora: necesitas un minuto con Dios.",
    ],
    "B": [
        "Si hoy sientes que ya no puedes más, escucha esto.",
        "Dios no se olvidó de ti en medio de esta tormenta.",
        "Nadie te dijo esto cuando estabas mal, pero hoy lo necesitas.",
        "Lo que estás cargando no lo tienes que cargar solo.",
        "Hay una oración para los días en los que duele todo.",
    ],
    "C": [
        "Esta historia de la Biblia te va a dejar pensando.",
        "En un minuto vas a entender una de las escenas más fuertes del evangelio.",
        "No es un cuento: pasó hace dos mil años y sigue hablando hoy.",
        "Mira lo que hizo Jesús cuando todos se rindieron.",
        "Muchos conocen el final, pocos conocen el detalle.",
    ],
    "D": [
        "La fe no es creer que todo está bien: es creer que Dios está.",
        "Este es el versículo que cambia la forma de ver los problemas.",
        "Si necesitas un milagro, empieza por esta oración.",
        "No necesitas una fe enorme, solo una fe real.",
        "Lo que para ti es imposible, para Dios tiene otro nombre.",
    ],
    "E": [
        "Si tu familia está pasando por algo, ora esto hoy.",
        "Una bendición corta que puedes decir en la mesa.",
        "El hogar no se construye con cosas, se construye con esto.",
        "Dedica treinta segundos a las personas que amas.",
        "Esto cambia el ambiente de una casa en un minuto.",
    ],
}

REFLECT: dict[str, list[str]] = {
    "A": [
        "No se trata de tener el día perfecto, se trata de no caminar solo.",
        "Cuando le entregas la mañana a Dios, el resto del día cambia de dueño.",
        "La prisa nos roba la paz; una pausa nos la devuelve.",
    ],
    "B": [
        "El dolor es real, pero no es el final de la historia.",
        "Perdonar no significa que no dolió; significa que no te vas a quedar ahí.",
        "Dios trabaja también en los días en los que no ves nada.",
    ],
    "C": [
        "Los discípulos no eran héroes: eran personas comunes que confiaron.",
        "Cada milagro del evangelio empieza con alguien que se atrevió a acercarse.",
        "La Biblia no esconde los errores de su gente; por eso se puede creer en ella.",
    ],
    "D": [
        "La fe no niega el problema: le pone delante a Dios.",
        "La gracia no se gana, se recibe.",
        "Creer es dar el paso antes de ver el puente completo.",
    ],
    "E": [
        "Una familia bendecida no es una familia perfecta, es una familia que ora.",
        "El amor se nota en lo pequeño: una llamada, una mesa compartida.",
        "Bendecir a los tuyos es una decisión diaria, no un sentimiento.",
    ],
}

PRAYER: dict[str, list[str]] = {
    "A": [
        "Señor, gracias por este día que me regalas. Guía mis pasos y dame paz. Amén.",
        "Padre, toma mis planes y hazlos los tuyos. Cuida a mi familia hoy. Amén.",
    ],
    "B": [
        "Dios, tú conoces lo que estoy sintiendo. Sosténme y ayúdame a soltar lo que me pesa. Amén.",
        "Señor, sana lo que está roto y dame fuerzas para perdonar. Amén.",
    ],
    "C": [
        "Jesús, gracias por acercarte a los que nadie miraba. Ayúdame a confiar como ellos. Amén.",
        "Señor, abre mis oídos a tu Palabra y mi corazón a tu voluntad. Amén.",
    ],
    "D": [
        "Dios, aumento mi fe hoy. Confío en lo que tú puedes hacer. Amén.",
        "Padre, gracias por la salvación que no merezco y por la esperanza que me das. Amén.",
    ],
    "E": [
        "Señor, bendice mi casa, mi mesa y a cada persona que amo. Amén.",
        "Padre, guarda a mis hijos y a mis padres; danos unidad y paz. Amén.",
    ],
}

CTA: dict[str, list[str]] = {
    "A": [
        "Escribe «Amén» si hoy decides empezar con Dios.",
        "Comparte esto con alguien que necesita empezar bien el día.",
        "Guarda este video para tu oración de mañana.",
    ],
    "B": [
        "Escribe «Amén» si hoy entregas tu carga.",
        "Menciona a alguien que necesita escuchar esto hoy.",
        "Guarda este video para los días difíciles.",
    ],
    "C": [
        "¿Cuál de estas historias quieres que cuente completa? Escríbelo.",
        "Comparte si esta historia te recordó algo.",
        "Sígueme para la siguiente parte de la historia.",
    ],
    "D": [
        "Escribe «creo» si hoy eliges confiar.",
        "Comparte este video con quien necesita un milagro.",
        "Guarda el versículo y léelo esta noche.",
    ],
    "E": [
        "Etiqueta a tu familia y ora esto juntos.",
        "Escribe «bendice mi casa» y oramos contigo.",
        "Comparte con una mamá o un papá que lo necesite.",
    ],
}

# ---------------------------------------------------------------- 文案池扩充
# 每组账号一天发 3 条、两个账号共 6 条（C 组 6 条故事），
# 所以每组至少要有 6 条互不重复的钩子/感悟/祷告/引导，这里把池子放到 8–12 条，
# 保证同一天 30 条里没有重复的句子，多天循环也更慢。
HOOKS["A"] += [
    "Tu mañana no depende del café, depende de esta oración.",
    "Si el día se ve difícil, empieza aquí.",
    "Un minuto con Dios vale más que una hora de preocupación.",
    "Antes de abrir las redes, abre esta Palabra.",
    "Levántate, respira y ora esto.",
    "Bendice este día antes de que empiece.",
    "No empieces el día con el teléfono: empieza con esto.",
]
HOOKS["B"] += [
    "Si hoy solo puedes llorar, esta oración es para ti.",
    "Dios también escucha las oraciones que no sabes decir.",
    "Para el que está cansado de intentarlo otra vez.",
    "Cuando la casa está en silencio, Dios no lo está.",
    "Este mensaje es para alguien que casi se rinde.",
    "No tienes que tener fuerza: tienes que tener fe.",
    "Si hoy te rompiste, escucha esto antes de dormir.",
]
HOOKS["C"] += [
    "Abre esto y mira lo que pasó ese día.",
    "Un minuto, una escena, una verdad que no se olvida.",
    "La parte que casi nadie cuenta de esta historia.",
    "Lo que sucedió después de esa oración.",
    "Si alguna vez dudaste de un milagro, escucha.",
    "Esto pasó delante de testigos. Y está escrito.",
    "La historia empieza mal y termina de otra manera.",
]
HOOKS["D"] += [
    "Lo que Dios hizo una vez, puede hacerlo otra vez.",
    "Hay oraciones que parecen no tener respuesta. Mira esto.",
    "Un milagro no empieza con poder: empieza con fe.",
    "Si el grito de fe no te sale, escucha esto.",
    "El versículo que necesitas cuando ya no sabes qué hacer.",
    "No es coincidencia: es gracia.",
    "Hoy puedes creer otro poco.",
]
HOOKS["E"] += [
    "Ora esto en la mesa y mira la cara de los tuyos.",
    "Una bendición para los que todavía están en casa.",
    "Si tu casa necesita paz, empieza por esta oración.",
    "Los hijos aprenden de lo que ven antes de salir.",
    "Llama a esa persona: esto es para ustedes dos.",
    "Una familia que ora cambia de adentro hacia afuera.",
    "Bendice el nombre de los tuyos ahora mismo.",
]

REFLECT["A"] += [
    "Dios no pide el día entero, pide la primera parte.",
    "Lo que entregas en la mañana deja de pesarte al mediodía.",
    "La calma no llega de tener el control, sino de saber quién lo tiene.",
    "Una oración corta, hecha con fe, mueve más que mil pensamientos.",
    "El miedo grita temprano; la fe responde suave.",
    "Empieza con gratitud y el día se vuelve más ligero.",
    "Tu agenda es más corta que tu vida: pon a Dios primero.",
]
REFLECT["B"] += [
    "El consuelo no borra la herida, pero te sostiene mientras sana.",
    "Dios no llega tarde, aunque parezca tarde.",
    "Tu dolor no es castigo: es algo que Dios puede usar.",
    "El que lloró con otros un día también necesita ser abrazado.",
    "Esperar en Dios no es perder tiempo, es ganar paz.",
    "El perdón te libera a ti primero.",
    "También se puede orar con lágrimas: Dios entiende ese idioma.",
]
REFLECT["C"] += [
    "Jesús no eligió a los perfectos, eligió a los que dijeron sí.",
    "Los milagros no empezaron con algo grande, sino con algo simple.",
    "Leer estas historias te recuerda que Dios ya lo hizo antes.",
    "Un solo encuentro con Jesús puede cambiar el rumbo de una vida.",
    "El poder de estas escenas está en que eran personas reales.",
    "Cada página de la Biblia muestra que la fe se puede practicar.",
    "La Escritura no promete días fáciles, promete presencia.",
]
REFLECT["D"] += [
    "La fe pequeña puesta en un Dios grande es suficiente.",
    "El milagro rara vez se ve antes de dar el paso.",
    "No oras para convencer a Dios, oras para descansar en Él.",
    "A veces Dios responde con poder, y a veces con paciencia.",
    "Lo que Dios hace no depende de tu currículum, sino de su gracia.",
    "Creer cuando no ves, eso sí es fe.",
    "Tu oración de hoy puede ser el comienzo de otra historia.",
]
REFLECT["E"] += [
    "Tu casa no se bendice por el tamaño, sino por la oración.",
    "Un hijo que ve a su padre orar nunca olvida esa imagen.",
    "Decir bendiciones en voz alta cambia el ambiente.",
    "El amor sostiene cuando las palabras no alcanzan.",
    "La paz en casa se construye cada mañana, no de golpe.",
    "Orar por tu familia es la mejor inversión de tu tiempo.",
    "Un abrazo hoy puede reparar algo que se rompió hace años.",
]

PRAYER["A"] += [
    "Señor, en este momento te entrego mis preocupaciones. Dame claridad y calma. Amén.",
    "Padre, antes de correr me detengo: tú eres mi prioridad hoy. Amén.",
    "Dios, abre las puertas que solo tú puedes abrir y cierra las que no me convienen. Amén.",
    "Espíritu Santo, guía mis decisiones de hoy. Amén.",
    "Señor, dame un corazón agradecido en un día común y corriente. Amén.",
    "Padre, protege a mi familia y dame valentía para lo que viene. Amén.",
]
PRAYER["B"] += [
    "Señor, no entiendo lo que pasa, pero confío en ti en medio de esto. Amén.",
    "Jesús, si estás cerca del que sufre, acércate a mí hoy. Amén.",
    "Dios, quita la culpa que no me deja dormir y dame tu paz. Amén.",
    "Señor, dame fuerzas para perdonar incluso sin sentir ganas. Amén.",
    "Padre, escucha este suspiro que no sé explicar. Amén.",
    "Señor, levanta mi ánimo y recuérdame que estás conmigo. Amén.",
]
PRAYER["C"] += [
    "Jesús, ayúdame a escuchar tu Palabra como si fuera la primera vez. Amén.",
    "Señor, enséñame a confiar cuando no entiendo. Amén.",
    "Señor, gracias por acercarte a los que nadie miraba. Toca mi vida hoy. Amén.",
    "Jesús, en tus manos pongo lo que no puedo resolver. Amén.",
    "Padre, hazme un testigo sencillo de tu bondad. Amén.",
    "Espíritu, ilumina lo que todavía no veo. Amén.",
]
PRAYER["D"] += [
    "Señor, si es tu voluntad, sana lo que duele; y si no, dame paz. Amén.",
    "Padre, creo; ayúdame cuando la duda hable fuerte. Amén.",
    "Dios, dame una fe que siga aunque no vea el resultado. Amén.",
    "Señor, gracias por la gracia que no merezco. Amén.",
    "Padre, muéstrame hoy tu fidelidad. Amén.",
    "Señor, haz un milagro en mi corazón primero. Amén.",
]
PRAYER["E"] += [
    "Señor, pon tu mano sobre cada persona de mi casa. Amén.",
    "Padre, dame paciencia para amar a mi familia como merece. Amén.",
    "Señor, bendice a mis hijos en todo lo que hagan hoy. Amén.",
    "Dios, guarda la unidad de mi hogar y quita los pleitos. Amén.",
    "Señor, haz de mi mesa un lugar de paz. Amén.",
    "Padre, gracias por la familia que tengo y por la que me espera en ti. Amén.",
]

CTA["A"] += [
    "Comenta «buenos días» y lo oramos contigo.",
    "Si lo creíste, escribe «Amén» una vez.",
    "Marca el video y ora esto cada mañana.",
    "Comparte esto con quien empieza temprano.",
    "Envía esto a alguien que hoy necesita paz.",
]
CTA["B"] += [
    "Escribe «aún confío» y oramos por ti.",
    "Guarda este video para la próxima noche difícil.",
    "Comenta el nombre de alguien que necesita escuchar esto.",
    "Comparte si hoy necesitabas una palabra así.",
    "Si lloraste, escríbelo: eso también es oración.",
]
CTA["C"] += [
    "Comenta qué historia quieres escuchar mañana.",
    "Guarda esto para leerlo con calma.",
    "Sígueme: aquí se cuentan las historias completas.",
    "Comparte con alguien que ama la Biblia.",
    "Escribe «enséñame» si quieres más de estas historias.",
]
CTA["D"] += [
    "Escribe «estoy creyendo» si hoy decides confiar.",
    "Guarda esto para el día en que lo necesites.",
    "Comparte con alguien que espera un milagro.",
    "Comenta «Amén» y lo oramos contigo.",
    "Si creíste, regálame un corazón aquí abajo.",
]
CTA["E"] += [
    "Etiqueta a tu mamá o a tu papá.",
    "Guarda esto para tu próxima reunión familiar.",
    "Comenta «bendice mi hogar» y oramos por ti.",
    "Comparte con tu familia ahora mismo.",
    "Si lo necesitas, ora esto en voz alta hoy.",
]

EXTRA_HOOK_ZH = {
    "Tu mañana no depende del café, depende de esta oración.": "你的一天不靠那杯咖啡，而靠这段祷告。",
    "Si el día se ve difícil, empieza aquí.": "如果今天看起来很难，从这里开始。",
    "Un minuto con Dios vale más que una hora de preocupación.": "与神的一分钟，胜过一小时的担忧。",
    "Antes de abrir las redes, abre esta Palabra.": "先打开这话语，再打开手机。",
    "Levántate, respira y ora esto.": "起来，深呼吸，这样祷告。",
    "Bendice este día antes de que empiece.": "在一天开始前，先求祝福。",
    "No empieces el día con el teléfono: empieza con esto.": "别用手机开始一天，用这段话开始。",
    "Si hoy solo puedes llorar, esta oración es para ti.": "如果今天你只能流泪，这段祷告是为你。",
    "Dios también escucha las oraciones que no sabes decir.": "你说不出口的祷告，神也听见。",
    "Para el que está cansado de intentarlo otra vez.": "给那个已经懒得再试一次的人。",
    "Cuando la casa está en silencio, Dios no lo está.": "当屋里安静了，神没有安静。",
    "Este mensaje es para alguien que casi se rinde.": "这条是给差点放弃的人。",
    "No tienes que tener fuerza: tienes que tener fe.": "你不需要很有力气，你需要一点信心。",
    "Si hoy te rompiste, escucha esto antes de dormir.": "如果今天你碎了，睡前听这段。",
    "Abre esto y mira lo que pasó ese día.": "打开看看，那天发生了什么。",
    "Un minuto, una escena, una verdad que no se olvida.": "一分钟，一幕场景，一个忘不掉的真相。",
    "La parte que casi nadie cuenta de esta historia.": "这段故事里几乎没人讲过的那部分。",
    "Lo que sucedió después de esa oración.": "那次祷告之后，发生的事情。",
    "Si alguna vez dudaste de un milagro, escucha.": "如果你曾怀疑神迹，听这段。",
    "Esto pasó delante de testigos. Y está escrito.": "这是当着一群人的面发生的，而且被记录了下来。",
    "La historia empieza mal y termina de otra manera.": "故事开头很糟，结局却完全不同。",
    "Lo que Dios hizo una vez, puede hacerlo otra vez.": "神做过一次的事，还能再做一次。",
    "Hay oraciones que parecen no tener respuesta. Mira esto.": "有些祷告像没被回应。看看这段。",
    "Un milagro no empieza con poder: empieza con fe.": "神迹不是从能力开始，而是从信心开始。",
    "Si el grito de fe no te sale, escucha esto.": "如果你的信心喊不出来，听这段。",
    "El versículo que necesitas cuando ya no sabes qué hacer.": "当你不知道该怎么办时，你最需要这节经文。",
    "No es coincidencia: es gracia.": "那不是巧合，是恩典。",
    "Hoy puedes creer otro poco.": "今天，你可以再多信一点。",
    "Ora esto en la mesa y mira la cara de los tuyos.": "吃饭时这样祷告，看看家人的脸。",
    "Una bendición para los que todavía están en casa.": "给那些还在家里的人的祝福。",
    "Si tu casa necesita paz, empieza por esta oración.": "如果你的家需要平安，从这段祷告开始。",
    "Los hijos aprenden de lo que ven antes de salir.": "孩子学的，是你出门前所做的一切。",
    "Llama a esa persona: esto es para ustedes dos.": "给那个人打个电话：这条是给你们俩的。",
    "Una familia que ora cambia de adentro hacia afuera.": "祷告的家庭，是由内而外被更新的。",
    "Bendice el nombre de los tuyos ahora mismo.": "现在，就为你家人的名字祝福。",
}

EXTRA_REFLECT_ZH = {
    "Dios no pide el día entero, pide la primera parte.": "神不要你的一整天，只要你的开头。",
    "Lo que entregas en la mañana deja de pesarte al mediodía.": "早上交托的，中午就不再压你。",
    "La calma no llega de tener el control, sino de saber quién lo tiene.": "平安不是掌控一切，而是知道谁在掌权。",
    "Una oración corta, hecha con fe, mueve más que mil pensamientos.": "出于信心的一句短祷，胜过一千个念头。",
    "El miedo grita temprano; la fe responde suave.": "恐惧早早大声喊，信心温柔地回应。",
    "Empieza con gratitud y el día se vuelve más ligero.": "以感恩开始，这一天会轻一点。",
    "Tu agenda es más corta que tu vida: pon a Dios primero.": "你的日程比你的生命短：把神放前面。",
    "El consuelo no borra la herida, pero te sostiene mientras sana.": "安慰不能让伤口消失，却能托住你等它愈合。",
    "Dios no llega tarde, aunque parezca tarde.": "神没有迟到，只是看起来迟。",
    "Tu dolor no es castigo: es algo que Dios puede usar.": "你的痛不是惩罚，是神能使用的经历。",
    "El que lloró con otros un día también necesita ser abrazado.": "那个曾陪别人流泪的人，也需要被拥抱。",
    "Esperar en Dios no es perder tiempo, es ganar paz.": "等候神不是浪费时间，是换回平安。",
    "El perdón te libera a ti primero.": "饶恕，先把你自己释放出来。",
    "También se puede orar con lágrimas: Dios entiende ese idioma.": "也可以带着眼泪祷告，神懂这种语言。",
    "Jesús no eligió a los perfectos, eligió a los que dijeron sí.": "耶稣没挑完美的人，挑的是愿意说「好」的人。",
    "Los milagros no empezaron con algo grande, sino con algo simple.": "神迹不是从大事开始，是从小事开始。",
    "Leer estas historias te recuerda que Dios ya lo hizo antes.": "读这些故事，是提醒你神以前就做过。",
    "Un solo encuentro con Jesús puede cambiar el rumbo de una vida.": "一次与耶稣的相遇，能改写一生的方向。",
    "El poder de estas escenas está en que eran personas reales.": "这些场景的力量在于，他们都是真实的人。",
    "Cada página de la Biblia muestra que la fe se puede practicar.": "圣经每一页都说明，信心是可以实践的。",
    "La Escritura no promete días fáciles, promete presencia.": "圣经不承诺轻松的日子，只承诺同在。",
    "La fe pequeña puesta en un Dios grande es suficiente.": "小小的信心放在伟大的神手里，就够了。",
    "El milagro rara vez se ve antes de dar el paso.": "神迹很少在你迈步之前出现。",
    "No oras para convencer a Dios, oras para descansar en Él.": "祷告不是为了说服神，而是为了在祂里面安息。",
    "A veces Dios responde con poder, y a veces con paciencia.": "有时神用能力回应，有时用耐心。",
    "Lo que Dios hace no depende de tu currículum, sino de su gracia.": "神做不做，不取决于你的履历，而取决于祂的恩典。",
    "Creer cuando no ves, eso sí es fe.": "看不见时仍相信，这才叫信心。",
    "Tu oración de hoy puede ser el comienzo de otra historia.": "今天的祷告，可能是另一个故事的开始。",
    "Tu casa no se bendice por el tamaño, sino por la oración.": "家被祝福不是因为大小，而是因为祷告。",
    "Un hijo que ve a su padre orar nunca olvida esa imagen.": "一个看见父亲祷告的孩子，很难忘记那个画面。",
    "Decir bendiciones en voz alta cambia el ambiente.": "把祝福说出口，气氛就变了。",
    "El amor sostiene cuando las palabras no alcanzan.": "言语不够时，爱能托住。",
    "La paz en casa se construye cada mañana, no de golpe.": "家里的平安是每天早上建起来的，不是突然出现的。",
    "Orar por tu familia es la mejor inversión de tu tiempo.": "为家人祷告，是你时间最好的投资。",
    "Un abrazo hoy puede reparar algo que se rompió hace años.": "今天的一个拥抱，能修补多年以前的裂口。",
}

EXTRA_PRAYER_ZH = {
    "Señor, en este momento te entrego mis preocupaciones. Dame claridad y calma. Amén.":
        "主啊，此刻我把担忧交给你，赐我清明与平安。阿们。",
    "Padre, antes de correr me detengo: tú eres mi prioridad hoy. Amén.":
        "父啊，在奔跑之前我先停下，今天你是我的优先。阿们。",
    "Dios, abre las puertas que solo tú puedes abrir y cierra las que no me convienen. Amén.":
        "神啊，打开只有你能开的门，关掉对我不益的门。阿们。",
    "Espíritu Santo, guía mis decisiones de hoy. Amén.": "圣灵，引导我今天的每一个决定。阿们。",
    "Señor, dame un corazón agradecido en un día común y corriente. Amén.":
        "主啊，在平凡的一天里，给我一颗感恩的心。阿们。",
    "Padre, protege a mi familia y dame valentía para lo que viene. Amén.":
        "父啊，保守我的家人，赐我面对明天的勇气。阿们。",
    "Señor, no entiendo lo que pasa, pero confío en ti en medio de esto. Amén.":
        "主啊，我不明白发生了什么，但我在其中信靠你。阿们。",
    "Jesús, si estás cerca del que sufre, acércate a mí hoy. Amén.":
        "耶稣，你若靠近受苦的人，今天就靠近我。阿们。",
    "Dios, quita la culpa que no me deja dormir y dame tu paz. Amén.":
        "神啊，拿走那让我无法入睡的罪疚，赐我你的平安。阿们。",
    "Señor, dame fuerzas para perdonar incluso sin sentir ganas. Amén.":
        "主啊，即使没有感觉，也给我饶恕的力量。阿们。",
    "Padre, escucha este suspiro que no sé explicar. Amén.": "父啊，请听我这一声说不清的叹息。阿们。",
    "Señor, levanta mi ánimo y recuérdame que estás conmigo. Amén.":
        "主啊，抬起我的心情，提醒我你与我同在。阿们。",
    "Jesús, ayúdame a escuchar tu Palabra como si fuera la primera vez. Amén.":
        "耶稣，帮我像第一次那样听你的话。阿们。",
    "Señor, enséñame a confiar cuando no entiendo. Amén.": "主啊，在我看不懂的时候，教我相信。阿们。",
    "Señor, gracias por acercarte a los que nadie miraba. Toca mi vida hoy. Amén.":
        "主啊，谢谢你靠近无人看重的人，今天也触摸我。阿们。",
    "Jesús, en tus manos pongo lo que no puedo resolver. Amén.": "耶稣，我解决不了的事，交在你手里。阿们。",
    "Padre, hazme un testigo sencillo de tu bondad. Amén.": "父啊，让我成为你良善的简单见证。阿们。",
    "Espíritu, ilumina lo que todavía no veo. Amén.": "圣灵，照亮我还没看见的部分。阿们。",
    "Señor, si es tu voluntad, sana lo que duele; y si no, dame paz. Amén.":
        "主啊，若是你的旨意，就医治痛处；若不是，赐我平安。阿们。",
    "Padre, creo; ayúdame cuando la duda hable fuerte. Amén.": "父啊，我信；当怀疑大声时，求你帮我。阿们。",
    "Dios, dame una fe que siga aunque no vea el resultado. Amén.":
        "神啊，给我一种看不见结果也继续走的信心。阿们。",
    "Señor, gracias por la gracia que no merezco. Amén.": "主啊，感谢你不配得的恩典。阿们。",
    "Padre, muéstrame hoy tu fidelidad. Amén.": "父啊，今天让我看见你的信实。阿们。",
    "Señor, haz un milagro en mi corazón primero. Amén.": "主啊，先在我的心里行一个神迹。阿们。",
    "Señor, pon tu mano sobre cada persona de mi casa. Amén.": "主啊，把你的手放在我家里每一个人身上。阿们。",
    "Padre, dame paciencia para amar a mi familia como merece. Amén.": "父啊，给我耐心，好好爱我的家人。阿们。",
    "Señor, bendice a mis hijos en todo lo que hagan hoy. Amén.": "主啊，祝福我的孩子今天手所做的一切。阿们。",
    "Dios, guarda la unidad de mi hogar y quita los pleitos. Amén.": "神啊，保守我家的和睦，除去争吵。阿们。",
    "Señor, haz de mi mesa un lugar de paz. Amén.": "主啊，让我的餐桌成为平安之地。阿们。",
    "Padre, gracias por la familia que tengo y por la que me espera en ti. Amén.":
        "父啊，感谢我现在拥有的家人，也感谢在你里面等候的团聚。阿们。",
}

EXTRA_CTA_ZH = {
    "Comenta «buenos días» y lo oramos contigo.": "留言「早安」，我们为你祷告。",
    "Si lo creíste, escribe «Amén» una vez.": "如果你信了，就写一次「阿们」。",
    "Marca el video y ora esto cada mañana.": "收藏这条，每天早上这样祷告。",
    "Comparte esto con quien empieza temprano.": "分享给那个早起的人。",
    "Envía esto a alguien que hoy necesita paz.": "发给今天需要平安的人。",
    "Escribe «aún confío» y oramos por ti.": "写下「我仍相信」，我们为你祷告。",
    "Guarda este video para la próxima noche difícil.": "收藏这条，留给下一个难熬的夜晚。",
    "Comenta el nombre de alguien que necesita escuchar esto.": "留言写下那个需要听见这段话的人的名字。",
    "Comparte si hoy necesitabas una palabra así.": "如果今天你正需要这句话，就分享出去。",
    "Si lloraste, escríbelo: eso también es oración.": "如果你哭了，也写下来：那也是祷告。",
    "Comenta qué historia quieres escuchar mañana.": "留言告诉我，明天想听哪个故事。",
    "Guarda esto para leerlo con calma.": "收藏这条，慢慢读。",
    "Sígueme: aquí se cuentan las historias completas.": "关注我，这里把故事讲完整。",
    "Comparte con alguien que ama la Biblia.": "分享给爱读圣经的人。",
    "Escribe «enséñame» si quieres más de estas historias.": "写「教我」，我给你更多这样的故事。",
    "Escribe «estoy creyendo» si hoy decides confiar.": "如果你今天决定相信，写下「我在信」。",
    "Guarda esto para el día en que lo necesites.": "收藏这条，留给需要的那天。",
    "Comparte con alguien que espera un milagro.": "分享给正在等神迹的人。",
    "Comenta «Amén» y lo oramos contigo.": "留言「阿们」，我们为你祷告。",
    "Si creíste, regálame un corazón aquí abajo.": "如果你信了，给我点个心。",
    "Etiqueta a tu mamá o a tu papá.": "标记你的爸爸或妈妈。",
    "Guarda esto para tu próxima reunión familiar.": "收藏这条，下次家人聚会用。",
    "Comenta «bendice mi hogar» y oramos por ti.": "留言「祝福我家」，我们为你祷告。",
    "Comparte con tu familia ahora mismo.": "现在就分享给你的家人。",
    "Si lo necesitas, ora esto en voz alta hoy.": "如果你需要，今天就大声这样祷告。",
}

BASE_TAGS = ["#fe", "#Dios", "#Jesús", "#oración", "#biblia", "#cristianos", "#México", "#bendición"]
GROUP_TAGS = {
    "A": ["#oracióndelamañana", "#devocional", "#gratitud"],
    "B": ["#esperanza", "#perdón", "#ánimo"],
    "C": ["#historiasdelabiblia", "#evangelio", "#Jesús"],
    "D": ["#milagros", "#salvación", "#feenacción"],
    "E": ["#familia", "#bendicióndelhogar", "#hogar"],
}

IMAGE_STYLE = (
    "vertical 9:16 cinematic photo, warm golden natural light, shallow depth of field, "
    "Mexican everyday setting, authentic skin tones, soft film grain, no text, no watermark"
)
VIDEO_STYLE = (
    "vertical 9:16 handheld smartphone footage, slow push-in, natural window light, "
    "subtle camera shake, realistic Latin American home, no text overlay"
)


def _slot_kind(slot: str) -> str:
    try:
        hour = int(str(slot).split(":")[0])
    except Exception:
        return "general"
    if hour < 11:
        return "morning"
    if hour < 18:
        return "midday"
    return "evening"


def _rng(seed: str) -> random.Random:
    return random.Random(hashlib.sha256(seed.encode("utf-8")).hexdigest())


def _hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def _recent_fingerprints(days: int = 14) -> set[str]:
    since = (config.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    rows = db.query("SELECT fingerprint FROM topics WHERE topic_date >= ? AND fingerprint IS NOT NULL", (since,))
    return {r["fingerprint"] for r in rows}


def _used_verse_keys(day: str) -> list[str]:
    rows = db.query(
        "SELECT p.reference FROM topics p JOIN tasks t ON t.id = p.task_id "
        "WHERE t.task_date = ? AND p.reference IS NOT NULL",
        (day,),
    )
    return [r["reference"] for r in rows]


def _used_story_keys(day: str) -> list[str]:
    """当天 C 组已经用过的故事 id（同一故事一天内只用一次）。"""
    ids = {s["id"] for s in stories()}
    return [key for key in _used_verse_keys(day) if key in ids]


def _used_hooks(day: str, exclude_task_id: int | None = None) -> set[str]:
    rows = db.query(
        """
        SELECT s.hook_es FROM scripts s JOIN tasks t ON t.id = s.task_id
        WHERE t.task_date = ? AND (? IS NULL OR s.task_id <> ?) AND s.hook_es IS NOT NULL
        """,
        (day, exclude_task_id, exclude_task_id),
    )
    return {r["hook_es"] for r in rows}


def build_script(task: dict, account: dict, verse: dict, topic: tuple[str, str, str],
                 rng: random.Random, used_hooks: set[str] | None = None) -> dict[str, Any]:
    group = account["group_code"] if account["group_code"] in TOPICS else "A"
    slot = task.get("slot_time") or ""
    kind = _slot_kind(slot)
    topic_es, topic_zh, visual = topic

    used_hooks = used_hooks or set()
    fresh_hooks = [h for h in HOOKS[group] if h not in used_hooks] or HOOKS[group]
    hook = fresh_hooks[0] if fresh_hooks else rng.choice(HOOKS[group])
    reflect = rng.choice(REFLECT[group])
    prayer = rng.choice(PRAYER[group])
    cta = rng.choice(CTA[group])

    verse_intro = {
        "morning": "Escucha esta Palabra para tu mañana:",
        "midday": "Esta Palabra es para tu día:",
        "evening": "Antes de dormir, escucha esto:",
        "general": "Escucha esta Palabra:",
    }[kind]

    narration_es = (
        f"{hook} {verse_intro} «{verse['text_es']}» "
        f"{verse['ref_es']}. {reflect} {prayer} {cta}"
    )
    translation_zh = (
        f"{_hook_zh(group, hook)} 经文：「{verse['text_zh']}」（{verse['ref_zh']}）"
        f" {_reflect_zh(group, reflect)} {_prayer_zh(group, prayer)} {_cta_zh(group, cta)}"
    )

    title_es = f"{topic_es} | {verse['ref_es']}"
    title_zh = f"{topic_zh}｜{verse['ref_zh']}"

    # 三个镜头，供图片 + 剪辑使用；字幕控制在三行内，口播总长落在 15–28 秒
    scenes = [
        {"n": 1, "seconds": 2.6, "scene": visual,
         "shot": "primer plano, cámara lenta acercándose",
         "caption_es": _clip_clauses(hook, 100)},
        {"n": 2, "seconds": 4.2, "scene": f"{visual}, Biblia abierta en primer plano",
         "shot": "plano medio, ligero movimiento de mano",
         "caption_es": f"«{short_verse(verse['text_es'], 88)}» ({verse['ref_es']})"},
        {"n": 3, "seconds": 3.4, "scene": f"{visual}, manos entrelazadas en oración",
         "shot": "plano detalle, cámara fija",
         "caption_es": _clip_clauses(prayer, 105)},
    ]
    image_prompt = f"{visual}, {IMAGE_STYLE}"
    video_prompt = f"{visual}, {VIDEO_STYLE}"
    hashtags = " ".join(dict.fromkeys(BASE_TAGS + GROUP_TAGS.get(group, []) + _extra_tags(group, rng)))

    return {
        "group": group,
        "topic_es": topic_es,
        "topic_zh": topic_zh,
        "title_es": title_es,
        "title_zh": title_zh,
        "hook_es": hook,
        "narration_es": narration_es,
        "translation_zh": translation_zh,
        "scenes": scenes,
        "image_prompt": image_prompt,
        "video_prompt": video_prompt,
        "cta_es": cta,
        "hashtags": hashtags,
        "verse": verse,
    }


# ------------------------------------------------------------------ 圣经故事（C 组）
# 每条故事绑定固定经文 + 固定画面标签，保证「标题 / 经文 / 画面 / 配音」四者一致。

STORY_FILE = config.DATA_DIR / "story_verses.json"


@lru_cache(maxsize=1)
def stories() -> list[dict]:
    if not STORY_FILE.exists():
        return []
    try:
        return json.loads(STORY_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []


def story_by_id(story_id: str) -> dict | None:
    for story in stories():
        if story.get("id") == story_id:
            return story
    return None


def short_verse(text: str, limit: int = 130) -> str:
    """取经文的第一个分句，供口播与字幕使用（完整经文仍保留在脚本里）。"""
    text = re.sub(r"\s+", " ", text or "").strip()
    if len(text) <= limit:
        return text
    for sep in (";", ".", ":"):
        head = text[:limit]
        cut = head.rfind(sep)
        if cut >= 60:
            return head[: cut + 1].strip()
    cut = text[:limit].rfind(",")
    return (text[: cut + 1] if cut >= 60 else text[:limit]).strip()


# 主题 → 专属经文（按 ref_zh 指定），保证标题与经文讲的是同一件事
TOPIC_VERSES: dict[str, list[str]] = {
    # A 每日祈祷
    "Oración de la mañana para empezar con Dios": ["诗篇 5:3"],
    "Oración antes de dormir para descansar en paz": ["诗篇 4:8"],
    "Gracias a Dios por un nuevo día": ["耶利米哀歌 3:22-23"],
    "Oración corta para cuando sientes ansiedad": ["腓立比书 4:6-7"],
    "Pide protección para tu familia hoy": ["诗篇 91:1-2"],
    "Oración de 1 minuto antes de salir a trabajar": ["诗篇 121:1-2"],
    "Entrega tus planes a Dios esta mañana": ["诗篇 143:8"],
    "Oración para pedir sabiduría en las decisiones": ["诗篇 51:10"],
    "Descansa en Dios cuando todo pesa": ["诗篇 23:1-3"],
    "Oración de gratitud antes de comer": ["帖撒罗尼迦前书 5:16-18"],
    "Empieza el día con fe, no con miedo": ["诗篇 86:1-3"],
    "Oración por un corazón agradecido": ["诗篇 63:1"],
    # B 安慰
    "Dios está contigo en medio de la tormenta": ["以赛亚书 43:2"],
    "Cuando sientes que ya no puedes más": ["诗篇 34:18"],
    "Cómo perdonar cuando te han herido": ["以弗所书 4:32"],
    "Hay esperanza para tu familia": ["罗马书 8:28"],
    "Dios escucha tu oración de madrugada": ["诗篇 30:5"],
    "No estás solo en tu dolor": ["以赛亚书 41:10"],
    "Un mensaje de ánimo para tu corazón cansado": ["马太福音 11:28"],
    "Cómo soltar el rencor y dormir en paz": ["歌罗西书 3:13"],
    "Dios puede restaurar lo que se rompió": ["诗篇 147:3"],
    "Cuando la respuesta es 'espera'": ["哥林多后书 1:3-4"],
    "Una oración por quien te hizo daño": ["马太福音 6:14"],
    "Vuelve a empezar sin cargar el pasado": ["约翰福音 14:27"],
    # D 神迹救赎
    "Un milagro que cambió una vida": ["约翰福音 2:11"],
    "Fe del tamaño de una semilla": ["马太福音 17:20"],
    "Dios sigue haciendo milagros hoy": ["诗篇 77:14"],
    "La fe que mueve montañas": ["马可福音 10:52"],
    "Cómo nace la salvación": ["罗马书 10:9"],
    "Gracia: el regalo que no merecemos": ["以弗所书 2:8-9"],
    "Cuando Dios dice 'todavía no'": ["希伯来书 11:1"],
    "Una oración de fe por sanidad": ["雅各书 5:15"],
    "El poder de la oración constante": ["诗篇 107:20"],
    "Cree aunque no veas el resultado": ["约翰福音 20:29"],
    "La fe de la mujer que tocó su manto": ["马可福音 5:34"],
    "Redención: volver a casa": ["提多书 3:5"],
    # E 家庭祝福
    "Una bendición para tu familia hoy": ["诗篇 128:1-2"],
    "Oración por los hijos": ["诗篇 127:3"],
    "Cómo criar hijos con fe": ["箴言 22:6"],
    "Un hogar donde hay paz": ["腓立比书 4:7"],
    "Gracias por la familia que tengo": ["帖撒罗尼迦前书 1:2"],
    "Oración por el matrimonio": ["哥林多前书 13:4-7"],
    "Bendición para la mesa de tu casa": ["申命记 6:6-7"],
    "Cuando la familia está lejos": ["约书亚记 24:15"],
    "Perdón entre hermanos": ["诗篇 133:1"],
    "Oración por los abuelos": ["箴言 17:22"],
    "Un detalle de amor cambia un día": ["以弗所书 6:4"],
    "La promesa de Dios para tu casa": ["歌罗西书 3:20"],
}


def verse_for_topic(group: str, topic_es: str, used: list[str] | None = None) -> dict | None:
    """取该主题绑定的经文；这条今天用过了就换同组里最接近的后备经文。"""
    used = set(used or [])
    refs = TOPIC_VERSES.get(topic_es) or []
    pool = verses.by_group(group)
    by_ref = {v["ref_zh"]: v for v in pool}
    for ref in refs:
        item = by_ref.get(ref)
        if item and item["key"] not in used:
            return item
    fallback = [v for v in pool if v["key"] not in used] or pool
    return fallback[0] if fallback else None


def _clip_clauses(text: str, limit: int) -> str:
    """按子句边界收缩到 limit 字符内，保证不把半句话塞进字幕。"""
    text = re.sub(r"\s+", " ", text or "").strip()
    if len(text) <= limit:
        return text
    parts = re.split(r"(?<=[.;:,])\s+", text)
    out = ""
    for part in parts:
        trial = f"{out} {part}".strip()
        if len(trial) <= limit:
            out = trial
        else:
            break
    if out:
        return out
    return " ".join(text[:limit].split()[:-1]) or text[:limit]


def build_story_script(task: dict, account: dict, story: dict, rng: random.Random,
                       used_hooks: set[str] | None = None) -> dict[str, Any]:
    """用固定故事 + 固定经文生成脚本（C 组专用，杜绝图文不符）。"""
    group = "C"
    slot = task.get("slot_time") or ""
    kind = _slot_kind(slot)
    used_hooks = used_hooks or set()
    fresh_hooks = [h for h in HOOKS[group] if h not in used_hooks] or HOOKS[group]
    hook = fresh_hooks[0]
    reflect = rng.choice(REFLECT[group])
    prayer = rng.choice(PRAYER[group])
    cta = rng.choice(CTA[group])
    verse_intro = {
        "morning": "Escucha lo que dice la Palabra:",
        "midday": "Mira lo que dice la Escritura:",
        "evening": "Antes de dormir, escucha esto:",
        "general": "Escucha lo que dice la Escritura:",
    }[kind]
    verse = {
        "key": story["id"],
        "text_es": story["text_es"], "ref_es": story["ref_es"],
        "text_zh": story["text_zh"], "ref_zh": story["ref_zh"],
        "source": story.get("source", ""),
    }
    narration_es = (
        f"{hook} {story['summary_es']} {verse_intro} «{short_verse(story['text_es'])}» "
        f"{story['ref_es']}. {reflect} {prayer} {cta}"
    )
    translation_zh = (
        f"{_hook_zh(group, hook)} {story['summary_zh']} 经文：「{story['text_zh']}」"
        f"（{story['ref_zh']}） {_reflect_zh(group, reflect)} {_prayer_zh(group, prayer)} {_cta_zh(group, cta)}"
    )
    visual = f"{story['title_es']}, escena bíblica"
    hook_line = hook
    summary_line = short_verse(story["summary_es"], 60)
    scenes = [
        {"n": 1, "seconds": 3.0, "scene": visual,
         "shot": "plano general, cámara lenta acercándose",
         "caption_es": _clip_clauses(f"{hook_line} {summary_line}", 108)},
        {"n": 2, "seconds": 5.0, "scene": f"{visual}, primer plano de la escena",
         "shot": "plano medio, ligero movimiento",
         "caption_es": f"«{short_verse(story['text_es'], 82)}» ({story['ref_es']})"},
        {"n": 3, "seconds": 3.4, "scene": f"{visual}, manos entrelazadas en oración",
         "shot": "plano detalle, cámara fija",
         "caption_es": _clip_clauses(f"{reflect} {prayer}", 108)},
    ]
    return {
        "group": group,
        "story_id": story["id"],
        "topic_es": story["title_es"],
        "topic_zh": story["title_zh"],
        "title_es": f"{story['title_es']} | {story['ref_es']}",
        "title_zh": f"{story['title_zh']}｜{story['ref_zh']}",
        "hook_es": hook,
        "narration_es": narration_es,
        "translation_zh": translation_zh,
        "scenes": scenes,
        "image_prompt": f"{story['title_es']}, {IMAGE_STYLE}",
        "video_prompt": f"{story['title_es']}, {VIDEO_STYLE}",
        "image_tags": story.get("image_tags", []),
        "cta_es": cta,
        "hashtags": " ".join(dict.fromkeys(BASE_TAGS + GROUP_TAGS.get(group, []) + _extra_tags(group, rng))),
        "verse": verse,
    }


def _extra_tags(group: str, rng: random.Random) -> list[str]:
    pool = ["#feencasa", "#palabra", "#cristianostiktok", "#oraciónpoderosa", "#Diosestácontigo"]
    return rng.sample(pool, 2)


def _hook_zh(group: str, hook: str) -> str:
    table = {
        "Antes de tocar el teléfono, haz esta oración de un minuto.": "碰手机之前，先做这一分钟祷告。",
        "Si hoy te levantaste cansado, esto es para ti.": "如果你今天起床就很累，这条是给你的。",
        "Muchos empiezan el día con prisa; tú puedes empezar con Dios.": "很多人用匆忙开始一天，你可以用神开始。",
        "Repite esto en voz baja y mira cómo cambia tu mañana.": "低声重复这句话，看看你的清晨会怎么变。",
        "No necesitas una hora: necesitas un minuto con Dios.": "你不需要一小时，只需要一分钟与神同在。",
        "Si hoy sientes que ya no puedes más, escucha esto.": "如果你今天真的撑不住了，请听这段。",
        "Dios no se olvidó de ti en medio de esta tormenta.": "在这场风暴里，神没有忘记你。",
        "Nadie te dijo esto cuando estabas mal, pero hoy lo necesitas.": "你难受时没人对你说过这句，但今天你需要它。",
        "Lo que estás cargando no lo tienes que cargar solo.": "你背的东西，不必一个人背。",
        "Hay una oración para los días en los que duele todo.": "有一种祷告，是给什么都疼的日子。",
        "Esta historia de la Biblia te va a dejar pensando.": "这个圣经故事会让你想很久。",
        "En un minuto vas a entender una de las escenas más fuertes del evangelio.": "一分钟带你看懂福音里最有力量的一幕。",
        "No es un cuento: pasó hace dos mil años y sigue hablando hoy.": "这不是故事，它两千年前真实发生，今天仍在说话。",
        "Mira lo que hizo Jesús cuando todos se rindieron.": "看众人放弃时，耶稣做了什么。",
        "Muchos conocen el final, pocos conocen el detalle.": "很多人知道结局，少数人知道细节。",
        "La fe no es creer que todo está bien: es creer que Dios está.": "信心不是相信一切没事，而是相信神仍在。",
        "Este es el versículo que cambia la forma de ver los problemas.": "这节经文会改变你看问题的方式。",
        "Si necesitas un milagro, empieza por esta oración.": "如果你需要神迹，从这段祷告开始。",
        "No necesitas una fe enorme, solo una fe real.": "你不需要巨大的信心，只需要真实的信心。",
        "Lo que para ti es imposible, para Dios tiene otro nombre.": "你认为不可能的事，在神那里另有名字。",
        "Si tu familia está pasando por algo, ora esto hoy.": "如果你的家庭正经历难处，今天这样祷告。",
        "Una bendición corta que puedes decir en la mesa.": "一句可以在饭桌上说的短祝福。",
        "El hogar no se construye con cosas, se construye con esto.": "家不是用东西建起来的，是用这个。",
        "Dedica treinta segundos a las personas que amas.": "给你爱的人三十秒。",
        "Esto cambia el ambiente de una casa en un minuto.": "这能在一分钟内改变一个家的气氛。",
    }
    return table.get(hook) or EXTRA_HOOK_ZH.get(hook, "请听这段分享。")


def _reflect_zh(group: str, text: str) -> str:
    table = {
        "No se trata de tener el día perfecto, se trata de no caminar solo.": "重点不是拥有完美的一天，而是不必独自走。",
        "Cuando le entregas la mañana a Dios, el resto del día cambia de dueño.": "把清晨交给神，剩下的一天就换了主人。",
        "La prisa nos roba la paz; una pausa nos la devuelve.": "匆忙偷走平安，停顿把它还回来。",
        "El dolor es real, pero no es el final de la historia.": "痛苦是真的，但它不是故事的结局。",
        "Perdonar no significa que no dolió; significa que no te vas a quedar ahí.": "饶恕不代表没受过伤，而是不再留在原地。",
        "Dios trabaja también en los días en los que no ves nada.": "在你什么都看不见的日子里，神也在工作。",
        "Los discípulos no eran héroes: eran personas comunes que confiaron.": "门徒不是英雄，只是愿意相信的普通人。",
        "Cada milagro del evangelio empieza con alguien que se atrevió a acercarse.": "福音里的每个神迹，都始于一个敢靠近的人。",
        "La Biblia no esconde los errores de su gente; por eso se puede creer en ella.": "圣经没有隐藏自己人的错误，所以它可信。",
        "La fe no niega el problema: le pone delante a Dios.": "信心不否认问题，而是把神摆在问题前面。",
        "La gracia no se gana, se recibe.": "恩典不是赚来的，是领受的。",
        "Creer es dar el paso antes de ver el puente completo.": "相信，就是在看见整座桥之前先迈步。",
        "Una familia bendecida no es una familia perfecta, es una familia que ora.": "蒙福的家庭不是完美的家庭，而是祷告的家庭。",
        "El amor se nota en lo pequeño: una llamada, una mesa compartida.": "爱藏在细节里：一个电话、一张一起吃的饭桌。",
        "Bendecir a los tuyos es una decisión diaria, no un sentimiento.": "祝福家人是每天的决定，不是一时的感觉。",
    }
    return table.get(text) or EXTRA_REFLECT_ZH.get(text, "")


def _prayer_zh(group: str, text: str) -> str:
    table = {
        "Señor, gracias por este día que me regalas. Guía mis pasos y dame paz. Amén.":
            "主啊，感谢你赐下今天，引导我的脚步，赐我平安。阿们。",
        "Padre, toma mis planes y hazlos los tuyos. Cuida a mi familia hoy. Amén.":
            "父啊，接管我的计划，让它成为你的计划，今天看顾我的家人。阿们。",
        "Dios, tú conoces lo que estoy sintiendo. Sosténme y ayúdame a soltar lo que me pesa. Amén.":
            "神啊，你知道我的感受，扶持我，帮我放下重担。阿们。",
        "Señor, sana lo que está roto y dame fuerzas para perdonar. Amén.":
            "主啊，医治破碎之处，赐我饶恕的力量。阿们。",
        "Jesús, gracias por acercarte a los que nadie miraba. Ayúdame a confiar como ellos. Amén.":
            "耶稣，感谢你靠近无人看重的人，帮我像他们一样信靠。阿们。",
        "Señor, abre mis oídos a tu Palabra y mi corazón a tu voluntad. Amén.":
            "主啊，开通我的耳朵听你的话，敞开我的心顺服你。阿们。",
        "Dios, aumento mi fe hoy. Confío en lo que tú puedes hacer. Amén.":
            "神啊，今天我求你加增我的信心，我相信你能做。阿们。",
        "Padre, gracias por la salvación que no merezco y por la esperanza que me das. Amén.":
            "父啊，感谢你赐下我不配得的救恩和盼望。阿们。",
        "Señor, bendice mi casa, mi mesa y a cada persona que amo. Amén.":
            "主啊，祝福我的家、我的餐桌和我爱的每一个人。阿们。",
        "Padre, guarda a mis hijos y a mis padres; danos unidad y paz. Amén.":
            "父啊，保守我的儿女和父母，赐我们合一与平安。阿们。",
    }
    return table.get(text) or EXTRA_PRAYER_ZH.get(text, "")


def _cta_zh(group: str, text: str) -> str:
    table = {
        "Escribe «Amén» si hoy decides empezar con Dios.": "如果今天你决定与神同行，写下「阿们」。",
        "Comparte esto con alguien que necesita empezar bien el día.": "分享给需要好好开始一天的人。",
        "Guarda este video para tu oración de mañana.": "收藏这条视频，明天早晨用。",
        "Escribe «Amén» si hoy entregas tu carga.": "如果今天你愿意交托重担，写下「阿们」。",
        "Menciona a alguien que necesita escuchar esto hoy.": "今天圈出一个需要听见这段话的人。",
        "Guarda este video para los días difíciles.": "收藏它，留给难熬的日子。",
        "¿Cuál de estas historias quieres que cuente completa? Escríbelo.": "你想听哪个故事讲完整？留言告诉我。",
        "Comparte si esta historia te recordó algo.": "如果这故事让你想起什么，分享出去。",
        "Sígueme para la siguiente parte de la historia.": "关注我，看故事的下一段。",
        "Escribe «creo» si hoy eliges confiar.": "今天选择相信的话，写下「我相信」。",
        "Comparte este video con quien necesita un milagro.": "分享给需要神迹的人。",
        "Guarda el versículo y léelo esta noche.": "收藏这节经文，今晚读一遍。",
        "Etiqueta a tu familia y ora esto juntos.": "标记你的家人，一起这样祷告。",
        "Escribe «bendice mi casa» y oramos contigo.": "写下「祝福我家」，我们为你祷告。",
        "Comparte con una mamá o un papá que lo necesite.": "分享给需要的父母。",
    }
    return table.get(text) or EXTRA_CTA_ZH.get(text, "")


# ------------------------------------------------------------------ 生成与落库

def ensure_task_content(task_id: int, force: bool = False) -> tuple[bool, str, dict | None]:
    """为单条任务生成（或重新生成）选题 + 脚本，写库并返回内容。"""
    task = db.task_row(task_id)
    if not task:
        return False, "任务不存在", None
    account = db.get_account(int(task["account_id"]))
    if not account:
        return False, "账号不存在", None
    account = dict(account)

    existing = db.query_one("SELECT * FROM scripts WHERE task_id = ? ORDER BY id DESC LIMIT 1", (task_id,))
    if existing and not force:
        data = json.loads(_script_json(existing))
        return True, "已有脚本（未重新生成）", data

    group = account["group_code"] if account["group_code"] in TOPICS else "A"
    if verses.available() == 0:
        return False, "经文库为空，请先运行 tools\\fetch_bible.py", None

    day = task["task_date"]
    used_today = _used_verse_keys(day)
    # 重新生成时也把自己原来的经文/故事算作已占用，否则总会重新挑回同一条

    recent_fp = _recent_fingerprints(14)
    rng = _rng(f"{account['code']}-{day}-{task['seq']}-{config.now_iso()[:13]}")

    if group == "C" and stories():
        # C 组走「故事 → 专属经文 → 专属画面」固定配对，绝不随机错配
        used_stories = set(_used_story_keys(day))
        pool_story = [s for s in stories() if s["id"] not in used_stories] or stories()
        story = rng.choice(pool_story)
        data = build_story_script(dict(task), account, story, rng, _used_hooks(day, task_id))
        fingerprint = _hash(f"C|{story['id']}|{story['ref_es']}|{task['seq']}")
        verse = data["verse"]
    else:
        pool = TOPICS[group]
        chosen: tuple | None = None
        for _ in range(40):
            topic = rng.choice(pool)
            verse = verse_for_topic(group, topic[0], used_today)
            if not verse:
                continue
            fp = _hash(f"{group}|{topic[0]}|{verse['key']}|{task['seq']}")
            if fp not in recent_fp:
                chosen = (topic, verse, fp)
                break
        if chosen is None:
            topic = rng.choice(pool)
            verse = verse_for_topic(group, topic[0], used_today)
            if not verse:
                return False, "该主题组没有可用经文", None
            chosen = (topic, verse, _hash(f"{group}|{topic[0]}|{verse['key']}|{task['seq']}|fallback"))
        topic, verse, fingerprint = chosen

        data = build_script(dict(task), account, verse, topic, rng, _used_hooks(day, task_id))
    now_iso = config.now_iso()

    with db.connect() as conn:
        conn.execute("DELETE FROM topics WHERE task_id = ?", (task_id,))
        conn.execute("DELETE FROM scripts WHERE task_id = ?", (task_id,))
        conn.execute(
            """
            INSERT INTO topics (task_id, account_id, topic_date, title_es, title_zh, angle, reference, fingerprint, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, '已生成', ?)
            """,
            (
                task_id, account["id"], day, data["title_es"], data["title_zh"],
                data["topic_es"], verse["key"], fingerprint, now_iso,
            ),
        )
        conn.execute(
            """
            INSERT INTO scripts (task_id, account_id, title_es, hook_es, narration_es, translation_zh,
                                 scenes, image_prompt, video_prompt, cta_es, hashtags, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '已生成', ?)
            """,
            (
                task_id, account["id"], data["title_es"], data["hook_es"], data["narration_es"],
                data["translation_zh"], json.dumps(data["scenes"], ensure_ascii=False),
                data["image_prompt"], data["video_prompt"], data["cta_es"], data["hashtags"], now_iso,
            ),
        )
        conn.execute(
            "UPDATE tasks SET stage = CASE WHEN stage IN ('选题') THEN '脚本' ELSE stage END, updated_at = ? WHERE id = ?",
            (now_iso, task_id),
        )

    data["task_id"] = task_id
    data["account_code"] = account["code"]
    data["account_name"] = account["name"]
    data["slot_time"] = (dict(task)["slot_time"] or "") if task["slot_time"] is not None else ""
    db.log_event("INFO", "content", f"{account['code']} 第 {task['seq']} 条脚本已生成（{verse['ref_zh']}）")
    return True, f"已生成：{data['title_zh']}", data


def _script_json(row) -> str:
    """把库里的脚本行还原成界面用的 dict JSON 文本。"""
    scenes = row["scenes"] or "[]"
    return json.dumps(
        {
            "title_es": row["title_es"],
            "hook_es": row["hook_es"],
            "narration_es": row["narration_es"],
            "translation_zh": row["translation_zh"],
            "scenes": json.loads(scenes) if scenes else [],
            "image_prompt": row["image_prompt"],
            "video_prompt": row["video_prompt"],
            "cta_es": row["cta_es"],
            "hashtags": row["hashtags"],
        },
        ensure_ascii=False,
    )


def load_script(task_id: int) -> dict | None:
    row = db.query_one("SELECT * FROM scripts WHERE task_id = ? ORDER BY id DESC LIMIT 1", (task_id,))
    if not row:
        return None
    data = json.loads(_script_json(row))
    topic = db.query_one("SELECT * FROM topics WHERE task_id = ?", (task_id,))
    if topic:
        data["topic_es"] = topic["title_es"]
        data["topic_zh"] = topic["title_zh"]
        verse = verses.get(topic["reference"] or "")
        if verse:
            data["verse"] = verse
        else:
            story = story_by_id(topic["reference"] or "")
            if story:
                data["story_id"] = story["id"]
                data["image_tags"] = story.get("image_tags", [])
                data["image_prompt"] = f"{story['title_es']}, {IMAGE_STYLE}"
                data["verse"] = {
                    "key": story["id"],
                    "text_es": story["text_es"], "ref_es": story["ref_es"],
                    "text_zh": story["text_zh"], "ref_zh": story["ref_zh"],
                    "source": story.get("source", ""),
                }
    return data


def ensure_day(day: str | None = None, force: bool = False) -> tuple[bool, str]:
    """把当天所有任务都补上选题和脚本。"""
    day = day or config.today()
    rows = db.tasks_for_day(day)
    if not rows:
        return False, "今天还没有任务，请先在主界面点「启动系统」。"
    made = skipped = failed = 0
    for task in rows:
        ok, msg, _ = ensure_task_content(int(task["id"]), force=force)
        if ok and "已生成：" in msg:
            made += 1
        elif ok:
            skipped += 1
        else:
            failed += 1
    db.log_event("INFO", "content", f"{day} 脚本：新生成 {made}，已有 {skipped}，失败 {failed}")
    if failed:
        return False, f"脚本生成：新生成 {made} 条，已有 {skipped} 条，失败 {failed} 条（详情见日志）"
    return True, f"脚本生成完成：新生成 {made} 条，已有 {skipped} 条"


def preview_plan(day: str | None = None) -> list[dict]:
    """今日 30 条的选题/经文预览（不写库，用于界面展示）。"""
    day = day or config.today()
    rows = db.query(
        """
        SELECT t.id, t.seq, t.slot_time, a.code, a.group_code, tp.title_zh, tp.reference, s.id AS script_id
        FROM tasks t JOIN accounts a ON a.id = t.account_id
        LEFT JOIN topics tp ON tp.task_id = t.id
        LEFT JOIN scripts s ON s.task_id = t.id
        WHERE t.task_date = ? ORDER BY a.code, t.seq
        """,
        (day,),
    )
    return [dict(r) for r in rows]
