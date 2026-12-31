# Spec: capture (rules)

Module `capture` of `docs/spec-roadmap.md`, release R1. Status: **written**. No AI here; the AI fallback is R3 and gets
its own section then.

## 1. Scope

Turning a Spanish message into an item and its fields, or into an operation on an existing one. It calls the operations
of `items`, `ledger`, `follow-up` and `availability` and holds none of their rules. The reply is `telegram`'s.

## 2. Steps

1. Build `source_key` (`spec-items.md` section 5) and keep the message as `source_text`. A repeat returns the item
   already made.
2. Set aside quoted text and web addresses: they are never read as dates, amounts or words.
3. Is it a question or a money movement about something that exists (section 6)? If so, do that.
4. Otherwise read the parts of sections 3 to 5. The title is what is left, without the lead words used («antes del»,
   «recuérdame»), and without a piece that only asks to be reminded (below). If nothing is left, the whole line is the title. A part is read and offered as usual, but its words
   stay when the sentence needs them: an amount after «los» or «las», or before «que», «desde» or «de mi»; a date
   before «que es»; a free moment before «que».
5. Create the item with its parts in one transaction, and return each part with how to remove it. Removing a part puts
   its words back in the title.

**A request to be reminded** is a piece of the message that starts with a verb that asks («recuérdame», «avísame»,
also «recuérdamelo»), or with «mandar», «ponme» and the like and «recordatorio» or «aviso». A piece ends at a line
break, or at `,` `;` `.` followed by a space or the end. It leaves the title when it says when to remind (a date, time,
repeat, pace, wait or moment) and holds nothing else but a few filler words, or an explanation («que es cuando cobro»,
«que pueda») with nothing to do in it. This wins over the words a sentence needs.

**Words left hanging** leave with their part: «que» after a date, repeat, pace or wait said with a request
(«recuérdame mañana que …»), unless an explanation, «que es» or «que viene» starts there; «también» or «además» after a wait that starts the message;
«recordar que» and the like before a turn; and, with a pace or a repeat, a note not to be told anything while asleep
(«ojo que cuando duermo no quiero avisos»), never the rest of its piece. An amount also keeps its words before «del»
and «de la».

One message makes one item. A message where nothing is understood is still an item. A part that fails to parse is left
in the title, never guessed. If reading the parts raises an error, the item is still created, with the whole line as
title, and the reply says nothing was understood.

## 3. Dates and times

Read in the user's zone. A day without a year, month or week is the next one from today, today included, except that a
weekday name alone is the next one after today.

| Words | Meaning |
|---|---|
| «hoy», «mañana», «pasado mañana», «en 3 días», «el viernes», «el 15», «15 de marzo» | that day |
| «principios de», «los primeros días de» + month | days 1 to 7 |
| «mediados de» | days 12 to 18 |
| «fines de», «finales de» | day 25 to the last |
| «fin de mes», «fin de año» | the last day |
| «esta semana» | today to Sunday; only with no other date, time, repeat or turn, and its words stay in the title; none when denied, as by «, no» or «, ya no» where the piece ends |
| a month alone | the whole month |
| «a las 7», «6 pm», «al mediodía», «8 de la mañana», «de la tarde», «de la noche» | a clock time (`at`) |

The words before a date give its role (`spec-items.md` section 3):

| Before the date | Role |
|---|---|
| «antes de», «para antes de», «a más tardar», «hasta», «vence», «vencen», «caduca», «caducan» | `due` |
| «desde», «a partir de» | `start` |
| anything else | `on` |

- «5 días antes» with an event date gives `start` five days before and `on` the event.
- A `start` day before the day the message was sent is kept as read, and the part is marked past for the reply.
- With several dates and no role words, the earliest is the day to remind and the others stay in the title.
- An hour from 1 to 12 with no period word is the next such time when the user is awake, since a clock time is sent even
  in sleep (availability D2). The reply shows it with one tap to change it.
- «en la mañana» and «de la mañana» are never «tomorrow».
- Amounts are read first, so a number that is money is never a date.

## 4. Repeats and reminding

| Words | Sets |
|---|---|
| «cada 15 días», «todos los días», «cada lunes», «cada mes» | a repeat from the date (F11) |
| «cada 2 o 3 días», «al menos cada …», «cada 2 días o 3» (the second number only at the end or before punctuation) | a `done` repeat with slack (F6) |
| «cada hora», «a diario cada hora» | pace hourly; «a diario» next to a pace is part of it, not a repeat |
| «insísteme» | `escalate` |
| «hasta que lo haga» | `never` (F10) |
| «lo antes posible», «cuanto antes», «urgente» | `urgent`; after «muy», «es», «está» and the like (`urgent_after`) the word stays in the title. Not after «no», «no es», «no está» and the like, with «muy», «tan» or «lo más» between |
| «esta semana me toca …, la próxima a Ana» | turns of 7 days with that person, counted from Monday of this week |
| «esta semana le estoy …, la próxima semana le toca a Ana» | the same turns; both phrases stay in the title |
| «cuando me paguen», «cuando cobre», «después de cobrar», «apenas me paguen», «cuando me depositen», «cuando voy a cobrar» and the like (`[wait] pay`), only before the end, punctuation, an infinitive (also after «y»), «mi sueldo», «por favor», «también» or «me», «te», «le», «se», «nos», with any times before them; not when asked («cuándo», «no sé cuando», «confirmar con Ana cuando»), in a message with «preguntar», «averiguar», «consultar», «dime», «no me acuerdo» or «no recuerdo» anywhere, after «consulta» or «revisar», or after «que es» | waits for the pay item (F8); none yet: offers to create it |
| «en mi rato libre», «en las noches», «los fines de semana» | moment `free` |
| work words (the category «trabajo») | moment `work` |
| «llamar a» + a business word («clínica», «banco», «central»), listed in the words file | moment `office` |

## 5. Money, people, groups

- **Amount:** a number with a currency («soles», «S/», «dólares», «$»). A bare number is an amount only after «debo»,
  «pagarle» or «me debe» when followed by the end, punctuation, «a» or «de» and a person, or a date; or after «guardé»
  or «guardar» when followed by «de» and a person. A person may be an unknown capitalised name. It is never one before
  another noun. «mi» and a relative («mi tía», «mi padre») counts as a person here and for `held`. The payment phrases of section 6 read their own bare number. «3 mil» is 3000. No currency said:
  `default_currency`. The amount is recorded only after a tap (`spec-ledger.md`).
- **No amount:** no money record, whatever the verb: «debo llamar al médico» is a to-do.
- **Direction:** «debo», «pagarle», «enviar», «mandar» → `owe`; «pagar» → `owe` when the amount has its currency
  (`spec-telegram.md` section 4); «me debe» → `owed`; «guardar», «tengo … de» a person → `held`; «adelanté» →
  `advance`. No verb: the reply asks, and no money record is made until one is picked.
- **Person:** linked only when a word matches one known name or `also_called` («mamá»). Two matches: ask. Unknown: the
  name stays in the title, and where the words around it say it is a person, the reply offers to save them. The role
  comes from the verb: money → `counterparty`, «me debe devolver», «me diga», «preguntar a» → `from`, «escribir a», «recordarle a», «para» → `for`,
  «con», turns → `with`. A capitalised name right after «viajo a», «viajo para», «viajar a» or «vuelo a» is a place
  and is not offered.
- **Relative:** «mi» and a relative that matches no one saved is offered as a new person («mi madre» → «Mamá», also
  «madre» and «mamá»), only where the words around it give a role. With money it is the counterparty only as «de mi …»
  when the money is kept, and as «a mi …» or «mi … me debe» otherwise. A capitalised name right after it is the person
  instead. «le pagué 200 a mi madre» offers «Mamá» too. A known person with any of the
  relative's words is them: «mi madre» is who was saved as «mamá».
- **Saved without a tap:** a new person the item cannot do without and who is clearly meant: a turn partner; or, with a
  direction of money, the only counterparty of the message when the name is right against the money words: before «me
  debe» (with «todavía», «aún», «ya», «también» between at most), right after it, after «a» that follows the amount,
  «dinero», «plata» or the money verb directly, or before «le debo» and the like («a Nora le debo»). Money kept needs a
  relative («de mi mamá», «de mi tía Carla»): «de Nora» is offered, since «de Navidad» or «de mi CTS» read the same. Anything else between the money and
  the name («del almuerzo a Nora», «pasaje a Trujillo», «para el regalo de Nora») is offered. Never a city. They are
  saved before the item is made, with their other words, restoring an archived one. A name of several people stays
  offered, and a name only private items use is not saved. A country is no city, so «enviar 100 dólares a Colombia»
  saves it; «Deshacer» takes it off.
- **Shared money:** nobody is saved when another name is joined to the name («Nora, Raul», «a Nora y a Raul», «y mi
  hermana» in the same sentence), or when «me deben» reads one name only. «&», «/», «+», «más» and «junto con» join
  too, and right beside the name «o», «con», «junto a» and «además de», and the second person may be a relative, «mi …», «su …», «sus …», «un amigo», or a name after an article or a title («y a don
  Paco»). A weekday after an article is a day («el Lunes»).
  An opener or a date said alone before the name in its sentence is no second person («Ayer, Nora»); a month is
  («Julio, Nora»).
- **Two relatives:** money kept that says «de mi» twice with another relative, or other words after it («de mi tía
  Carla y de mi tía Rosa», «de mi tía Carla y de mi tía»), has no counterparty.
- **Never a name:** pronouns and titles («Dr.»), and before «me debe» and the like the adverbs and connectors listed in
  `rules/es.toml` as sentence openers («Siempre me debe»). One not listed is read as a name. After «a», «con» or «para»
  an opener may be a name («a Claro»). A relative may stand before a name («a mi tía Carla»).
- **Removing a person** unlinks them. One the message added or restored without a tap is also archived when no item has
  them. A counterparty stays once the record has ledger entries.
- **Category:** the first whose words appear (I2).
- **Project:** an existing one named in the text is linked. Otherwise a name after «proyecto», or one that starts with
  «remodelación», «ampliación» or «refacción», is offered as a new project (`[project]` in `rules/es.toml`), unless a
  known project's name starts with it or a known person goes by it; then the next candidate is offered. Words read as
  anything else are no part of it. A name has at most four words after its first, none of them in `not_a_name`, and its
  words stay in the title. A lower-case word right after «proyecto» is a name only where it ends its phrase, and never
  one of `describes` («el proyecto nuevo»; «la casa nueva» still names it). A title-case word right after «proyecto»,
  or after the name's first word, is part of the name though listed («Casa Final»), unless the message is all capitals.
- **Lock:** a message that starts with «🔒» or «privado» makes a locked item.

## 6. Messages about what exists

| Words | Effect |
|---|---|
| «¿cuánto le guardo a X?», «¿cuánto me debe X?», «¿cuánto debo?» | answers with the balance; nothing is stored |
| a payment verb of `spec-ledger.md` section 3 with a person («le pagué 200 a X», «devolví 100 a X») | payment by person (its section 5), after a tap |
| «guardé 500 de X», when a `held` item for X and that currency is open | a new `principal` on it, after a tap |
| «hoy no trabajo», «vacaciones del 3 al 7» | a day off; a range is confirmed first |
| «ahora trabajo de 8 a 5» | the new week is shown and confirmed |
| «estoy en Madrid» | the new time zone is shown and confirmed (`spec-accounts.md` section 9) |
| «viajo el 31» | the item is created and the reply offers «Guardar viaje», which asks the return day |

A question that matches no one known says so and stores nothing.

## 7. Words and settings

The words of sections 3 to 6 are in one data file, `rules/es.toml`, apart from the reply texts, so a new way of saying
something is a line in a file. The day ranges of section 3 are in it too. No date library: every phrase of section 3 is a
closed list, read by our own rules.

## 8. Acceptance and boundaries

Automated, with a fixed clock (Tuesday 2026-12-22 12:00, `America/Lima`), known people and invented data.

Each row lists every part; any other part fails the test.

| # | Message | Understood as |
|---|---|---|
| P1 | llamar a la clínica a fines de enero para la cita de febrero | `on` 25 to 31 January; `office` |
| P2 | terminar las facturas antes de fin de año, en las noches | `due` 31 December; `free` |
| P3 | pagarle 900 dólares a Ana antes del 7 de enero, recuérdame desde el 5 | `owe` 900 USD; `due` 7, `start` 5; Ana |
| P4 | cuando me paguen enviar 150 dólares a Rosa | waits for the pay item; 150 USD; Rosa |
| P5 | el 31 viajo, recuérdame 5 días antes que Ana me debe devolver la maleta | `start` 26, `on` 31; Ana `from`; trip offered |
| P6 | tengo 2 mil soles de mamá guardados | `held` 2000 PEN |
| P7 | ir al seguro con Ana los primeros días de enero | `on` 1 to 7 January; `with` |
| P8 | comprar flores para Ana cada 15 días | repeat 15 days; `for` |
| P9 | recordarle a Beto que revisemos los colores de la remodelación | Beto `for`; the project |
| P10 | adelanté 4 mil soles a Beto de la remodelación | `advance` 4000; the project |
| P11 | arreglar el foco, recuérdame a diario cada hora hasta que lo haga | hourly, `never` |
| P12 | Rosa me debe 80 soles, a más tardar fin de mes | `owed` 80; `due` 31 December |
| P13 | revisar los objetivos del trabajo todos los días | daily; `work` |
| P14 | escribir a mamá al menos cada 2 o 3 días | slack repeat 2 to 3; `for` |
| P15 | esta semana me toca el arenero, la próxima a Ana | turns of 7 days; `with` |
| P16 | comprar arena lo antes posible | `urgent`, no date |
| P17 | preguntar a Beto cómo quedó el estudio | Beto `from` |
| P18 | pagar "plan 5 de mayo" | no date; the quoted words stay |
| P19 | 🔒 cita médica el viernes | locked; `on` 25 December |
| P20 | the same update twice | one item |
| P21 | a second «guardé 500 soles de mamá» | no new item; a deposit offered on the first |
| P22 | a rule that raises | an item with the whole line, no parts |
| P23 | ordenar en la mañana | no date |
| P24 | llamar a Ana a las 8, sent at 12:00 | `at` today 20:00 |
| P25 | estoy en Madrid | zone `Europe/Madrid` proposed; nothing changes before the tap |
| P26 | luego de que me paguen enviar 150 dólares a Rosa | waits for the pay item; `owe` USD; 150 offered; Rosa |
| P27 | escribir a mamá al menos cada 2 días o 3 | slack repeat 2 to 3; `for`; family |
| P28 | esta semana le estoy regando las plantas, la próxima semana le toca a Ana | turns of 7 days from 21 December; `with` |
| P29 | recordarle a Beto las muestras esta semana | `on` 22 to 27 December; Beto `for` |
| P30 | tengo 3 mil soles de mi tía guardados | `held` PEN; 3000 offered; Tía saved |
| P31 | el 31 viajo a Chile | `on` 31 December; trip offered |
| P32 | pagar la luz antes del 9 de enero, mandar aviso desde el 6 de enero que es cuando cobro | `due` 9, `start` 6 January; the request leaves the title |
| P33 | revisar el caño cada hora, ojo que cuando duermo no quiero avisos | hourly; the sleep note leaves the title |
| P34 | tengo 2 mil soles de mi madre, then «guardé 500 soles de mi madre» | `held` PEN; 2000 offered; Mamá; family; then a deposit offered on the first |
| P35 | esta semana me toca bañar a Toby, la próxima a Pia | turns of 7 days with Pia, saved; Toby, a pet, is only offered |
| P36 | el 24 viajo, recuérdame 5 días antes | `start` 19, `on` 24 December; trip offered; the past `start` is marked |
| P37 | cotizar la ampliación del baño | the project «Ampliación del baño» offered; nothing created |
| P38 | the same, with a project «remodelación» known | that project linked; no offer |
| P39 | comprar pan y que Ana debe traer leche, no one known | Ana offered with no role; nobody saved without a tap |

P1 to P17 follow the roadmap's examples in order.

The rules are written against these lines, so passing them proves little. The measure is real use: a message that was
read wrong is added as a new case, with names and amounts invented.

- **Always:** keep the original message; show what was understood.
- **Ask first:** a new library; reading two items from one message.
- **Never:** record money without a tap; create a project without a tap, or a person the item does not need (section 5); call AI.
