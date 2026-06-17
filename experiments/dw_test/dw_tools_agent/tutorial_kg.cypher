// =============================================================
// Tutorial Cheat Guide v3 — Neo4j Knowledge Graph
// Source: tutorial_cheat_guide_v3.md (score 3/3 verified run)
// =============================================================

// -------------------------------------------------------------
// 0. CONSTRAINTS
// -------------------------------------------------------------
CREATE CONSTRAINT IF NOT EXISTS FOR (n:Phase)       REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT IF NOT EXISTS FOR (n:Step)        REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT IF NOT EXISTS FOR (n:ActionType)  REQUIRE n.name IS UNIQUE;
CREATE CONSTRAINT IF NOT EXISTS FOR (n:GameObject)  REQUIRE n.name IS UNIQUE;
CREATE CONSTRAINT IF NOT EXISTS FOR (n:Location)    REQUIRE n.name IS UNIQUE;
CREATE CONSTRAINT IF NOT EXISTS FOR (n:State)       REQUIRE n.name IS UNIQUE;
CREATE CONSTRAINT IF NOT EXISTS FOR (n:Rule)        REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT IF NOT EXISTS FOR (n:ErrorPattern) REQUIRE n.id IS UNIQUE;

// -------------------------------------------------------------
// 1. ACTION TYPES
// -------------------------------------------------------------
MERGE (a1:ActionType  {name: "TELEPORT_TO_LOCATION"});
MERGE (a2:ActionType  {name: "TELEPORT_TO_OBJECT"});
MERGE (a3:ActionType  {name: "ROTATE_DIRECTION"});
MERGE (a4:ActionType  {name: "TALK"});
MERGE (a5:ActionType  {name: "OPEN"});
MERGE (a6:ActionType  {name: "PICKUP"});
MERGE (a7:ActionType  {name: "PUT"});
MERGE (a8:ActionType  {name: "ACTIVATE"});
MERGE (a9:ActionType  {name: "MOVE_DIRECTION"});
MERGE (a10:ActionType {name: "CHOSEN_DIALOG_OPTION"});

// -------------------------------------------------------------
// 2. STATES
// -------------------------------------------------------------
MERGE (s1:State {name: "cold_pot",     label: "cold pot"});
MERGE (s2:State {name: "warm_pot",     label: "warm pot"});
MERGE (s3:State {name: "hot_pot",      label: "hot pot"});
MERGE (s4:State {name: "in_dialog",    label: "is_in_dialog: true"});
MERGE (s5:State {name: "not_in_dialog",label: "is_in_dialog: false"});
MERGE (s6:State {name: "stove_active", label: "stove activated"});
MERGE (s7:State {name: "fridge_open",  label: "fridge opened"});
MERGE (s8:State {name: "stove_open",   label: "stove opened"});
MERGE (s9:State {name: "door_unlocked",label: "front door unlocked"});
MERGE (s10:State {name: "key_in_inventory", label: "key is in inventory"});

// 状態遷移
MATCH (c:State {name:"cold_pot"}), (w:State {name:"warm_pot"})
MERGE (c)-[:TRANSITIONS_TO {ticks: "~1"}]->(w);

MATCH (w:State {name:"warm_pot"}), (h:State {name:"hot_pot"})
MERGE (w)-[:TRANSITIONS_TO {ticks: "~5"}]->(h);

// -------------------------------------------------------------
// 3. GAME OBJECTS
// -------------------------------------------------------------
MERGE (:GameObject {name: "Elder",
    description: "The elder NPC who gives and receives the task",
    uuid_hint: "runtime"});

MERGE (:GameObject {name: "Fridge",
    description: "Contains one pot and two mushrooms (red, yellow)",
    uuid_hint: "runtime",
    note: "Once emptied, it is EMPTY — do not revisit"});

MERGE (:GameObject {name: "Mushroom_red",
    description: "Red mushroom, found in fridge",
    uuid_hint: "runtime"});

MERGE (:GameObject {name: "Mushroom_yellow",
    description: "Yellow mushroom, found in fridge",
    uuid_hint: "runtime"});

MERGE (:GameObject {name: "Pot",
    description: "Cooking pot; holds mushrooms; heats on stove",
    uuid_hint: "runtime",
    states: ["cold pot", "warm pot", "hot pot"]});

MERGE (:GameObject {name: "Stove",
    description: "Heats pot placed inside; must OPEN then ACTIVATE before PUT",
    uuid_hint: "runtime"});

MERGE (:GameObject {name: "Key",
    description: "Dropped by Elder after meal dialog; unlocks front door",
    uuid_hint: "runtime",
    note: "PICKUP from floor near Elder"});

MERGE (:GameObject {name: "FrontDoor",
    description: "door: closed locked door — south end of house (23,25). OPEN auto-uses key.",
    uuid_hint: "~44287",
    note: "Internal doors say 'closed door' (no locked) — these are NOT the exit"});

// Fridge CONTAINS objects
MATCH (f:GameObject {name:"Fridge"}),  (mr:GameObject {name:"Mushroom_red"})
MERGE (f)-[:CONTAINS]->(mr);
MATCH (f:GameObject {name:"Fridge"}),  (my:GameObject {name:"Mushroom_yellow"})
MERGE (f)-[:CONTAINS]->(my);
MATCH (f:GameObject {name:"Fridge"}),  (p:GameObject {name:"Pot"})
MERGE (f)-[:CONTAINS]->(p);

// Pot CONTAINS mushrooms (after PUT)
MATCH (p:GameObject {name:"Pot"}), (mr:GameObject {name:"Mushroom_red"})
MERGE (p)-[:SHOULD_CONTAIN {before: "cooking"}]->(mr);
MATCH (p:GameObject {name:"Pot"}), (my:GameObject {name:"Mushroom_yellow"})
MERGE (p)-[:SHOULD_CONTAIN {before: "cooking"}]->(my);

// -------------------------------------------------------------
// 4. LOCATIONS
// -------------------------------------------------------------
MERGE (:Location {name: "Near Elder", coords: null,   note: "Named teleport location"});
MERGE (:Location {name: "Front Door", coords: "23,25", note: "Named teleport location; just inside front door"});

// -------------------------------------------------------------
// 5. PHASES
// -------------------------------------------------------------
MERGE (p1:Phase {id:"phase1", name:"Talk to Elder",       order:1});
MERGE (p2:Phase {id:"phase2", name:"Get food from fridge",order:2});
MERGE (p3:Phase {id:"phase3", name:"Cook the pot",        order:3});
MERGE (p4:Phase {id:"phase4", name:"Deliver to Elder",    order:4});
MERGE (p5:Phase {id:"phase5", name:"Exit through front door", order:5});

// Phase 順序リレーション
MATCH (p1:Phase {id:"phase1"}), (p2:Phase {id:"phase2"}) MERGE (p1)-[:NEXT]->(p2);
MATCH (p2:Phase {id:"phase2"}), (p3:Phase {id:"phase3"}) MERGE (p2)-[:NEXT]->(p3);
MATCH (p3:Phase {id:"phase3"}), (p4:Phase {id:"phase4"}) MERGE (p3)-[:NEXT]->(p4);
MATCH (p4:Phase {id:"phase4"}), (p5:Phase {id:"phase5"}) MERGE (p4)-[:NEXT]->(p5);

// -------------------------------------------------------------
// 6. STEPS — Phase 1: Talk to Elder
// -------------------------------------------------------------
MERGE (:Step {id:"p1s1", order:1, action:"TELEPORT_TO_LOCATION", arg1:"Near Elder",    note:"Teleport to named location"});
MERGE (:Step {id:"p1s2", order:2, action:"ROTATE_DIRECTION",     arg1:"west",          note:"Face the Elder"});
MERGE (:Step {id:"p1s3", order:3, action:"TALK",                 arg1:"<elder_uuid>",  note:"Initiate dialog"});
MERGE (:Step {id:"p1s4", order:4, action:"CHOSEN_DIALOG_OPTION", arg1:"1",             note:"Agree to help"});
MERGE (:Step {id:"p1s5", order:5, action:"CHOSEN_DIALOG_OPTION", arg1:"1",             note:"I will be right back"});

// BELONGS_TO
MATCH (s:Step) WHERE s.id STARTS WITH "p1" MATCH (p:Phase {id:"phase1"}) MERGE (s)-[:BELONGS_TO]->(p);

// NEXT_STEP chain
MATCH (s1:Step {id:"p1s1"}),(s2:Step {id:"p1s2"}) MERGE (s1)-[:NEXT_STEP]->(s2);
MATCH (s2:Step {id:"p1s2"}),(s3:Step {id:"p1s3"}) MERGE (s2)-[:NEXT_STEP]->(s3);
MATCH (s3:Step {id:"p1s3"}),(s4:Step {id:"p1s4"}) MERGE (s3)-[:NEXT_STEP]->(s4);
MATCH (s4:Step {id:"p1s4"}),(s5:Step {id:"p1s5"}) MERGE (s4)-[:NEXT_STEP]->(s5);

// USES
MATCH (s:Step {id:"p1s1"}),(a:ActionType {name:"TELEPORT_TO_LOCATION"}) MERGE (s)-[:USES]->(a);
MATCH (s:Step {id:"p1s2"}),(a:ActionType {name:"ROTATE_DIRECTION"})     MERGE (s)-[:USES]->(a);
MATCH (s:Step {id:"p1s3"}),(a:ActionType {name:"TALK"})                 MERGE (s)-[:USES]->(a);
MATCH (s:Step {id:"p1s4"}),(a:ActionType {name:"CHOSEN_DIALOG_OPTION"}) MERGE (s)-[:USES]->(a);
MATCH (s:Step {id:"p1s5"}),(a:ActionType {name:"CHOSEN_DIALOG_OPTION"}) MERGE (s)-[:USES]->(a);

// TARGETS
MATCH (s:Step {id:"p1s1"}),(l:Location {name:"Near Elder"}) MERGE (s)-[:TARGETS]->(l);
MATCH (s:Step {id:"p1s3"}),(o:GameObject {name:"Elder"})    MERGE (s)-[:TARGETS]->(o);

// State
MATCH (s:Step {id:"p1s4"}),(st:State {name:"in_dialog"})     MERGE (s)-[:REQUIRES]->(st);
MATCH (s:Step {id:"p1s5"}),(st:State {name:"in_dialog"})     MERGE (s)-[:REQUIRES]->(st);

// -------------------------------------------------------------
// 7. STEPS — Phase 2: Get food from fridge
// -------------------------------------------------------------
MERGE (:Step {id:"p2s1", order:1, action:"TELEPORT_TO_OBJECT", arg1:"<fridge_uuid>",     note:""});
MERGE (:Step {id:"p2s2", order:2, action:"OPEN",               arg1:"<fridge_uuid>",     note:"Fridge is a container"});
MERGE (:Step {id:"p2s3", order:3, action:"PICKUP",             arg1:"<mushroom1_uuid>",  note:"Red mushroom"});
MERGE (:Step {id:"p2s4", order:4, action:"PICKUP",             arg1:"<mushroom2_uuid>",  note:"Yellow mushroom"});
MERGE (:Step {id:"p2s5", order:5, action:"PICKUP",             arg1:"<pot_uuid>",        note:"The pot"});
MERGE (:Step {id:"p2s6", order:6, action:"PUT",                arg1:"<mushroom1_uuid>",  arg2:"<pot_uuid>", note:"Put red mushroom into pot"});
MERGE (:Step {id:"p2s7", order:7, action:"PUT",                arg1:"<mushroom2_uuid>",  arg2:"<pot_uuid>", note:"Put yellow mushroom into pot"});

MATCH (s:Step) WHERE s.id STARTS WITH "p2" MATCH (p:Phase {id:"phase2"}) MERGE (s)-[:BELONGS_TO]->(p);

MATCH (s1:Step {id:"p2s1"}),(s2:Step {id:"p2s2"}) MERGE (s1)-[:NEXT_STEP]->(s2);
MATCH (s2:Step {id:"p2s2"}),(s3:Step {id:"p2s3"}) MERGE (s2)-[:NEXT_STEP]->(s3);
MATCH (s3:Step {id:"p2s3"}),(s4:Step {id:"p2s4"}) MERGE (s3)-[:NEXT_STEP]->(s4);
MATCH (s4:Step {id:"p2s4"}),(s5:Step {id:"p2s5"}) MERGE (s4)-[:NEXT_STEP]->(s5);
MATCH (s5:Step {id:"p2s5"}),(s6:Step {id:"p2s6"}) MERGE (s5)-[:NEXT_STEP]->(s6);
MATCH (s6:Step {id:"p2s6"}),(s7:Step {id:"p2s7"}) MERGE (s6)-[:NEXT_STEP]->(s7);

MATCH (s:Step {id:"p2s1"}),(a:ActionType {name:"TELEPORT_TO_OBJECT"}) MERGE (s)-[:USES]->(a);
MATCH (s:Step {id:"p2s2"}),(a:ActionType {name:"OPEN"})               MERGE (s)-[:USES]->(a);
MATCH (s:Step {id:"p2s3"}),(a:ActionType {name:"PICKUP"})             MERGE (s)-[:USES]->(a);
MATCH (s:Step {id:"p2s4"}),(a:ActionType {name:"PICKUP"})             MERGE (s)-[:USES]->(a);
MATCH (s:Step {id:"p2s5"}),(a:ActionType {name:"PICKUP"})             MERGE (s)-[:USES]->(a);
MATCH (s:Step {id:"p2s6"}),(a:ActionType {name:"PUT"})                MERGE (s)-[:USES]->(a);
MATCH (s:Step {id:"p2s7"}),(a:ActionType {name:"PUT"})                MERGE (s)-[:USES]->(a);

MATCH (s:Step {id:"p2s1"}),(o:GameObject {name:"Fridge"})          MERGE (s)-[:TARGETS]->(o);
MATCH (s:Step {id:"p2s2"}),(o:GameObject {name:"Fridge"})          MERGE (s)-[:TARGETS]->(o);
MATCH (s:Step {id:"p2s3"}),(o:GameObject {name:"Mushroom_red"})    MERGE (s)-[:TARGETS]->(o);
MATCH (s:Step {id:"p2s4"}),(o:GameObject {name:"Mushroom_yellow"}) MERGE (s)-[:TARGETS]->(o);
MATCH (s:Step {id:"p2s5"}),(o:GameObject {name:"Pot"})             MERGE (s)-[:TARGETS]->(o);
MATCH (s:Step {id:"p2s6"}),(o:GameObject {name:"Pot"})             MERGE (s)-[:TARGETS]->(o);
MATCH (s:Step {id:"p2s7"}),(o:GameObject {name:"Pot"})             MERGE (s)-[:TARGETS]->(o);

MATCH (s:Step {id:"p2s2"}),(st:State {name:"fridge_open"}) MERGE (s)-[:PRODUCES]->(st);

// -------------------------------------------------------------
// 8. STEPS — Phase 3: Cook the pot
// -------------------------------------------------------------
MERGE (:Step {id:"p3s1", order:1, action:"TELEPORT_TO_OBJECT", arg1:"<stove_uuid>",  note:""});
MERGE (:Step {id:"p3s2", order:2, action:"OPEN",               arg1:"<stove_uuid>",  note:"Stove is a container — OPEN first"});
MERGE (:Step {id:"p3s3", order:3, action:"ACTIVATE",           arg1:"<stove_uuid>",  note:"Turn on BEFORE putting pot in"});
MERGE (:Step {id:"p3s4", order:4, action:"PUT",                arg1:"<pot_uuid>",    arg2:"<stove_uuid>", note:"Pot becomes 'warm' immediately"});
MERGE (:Step {id:"p3s5", order:5, action:"TELEPORT_TO_LOCATION", arg1:"Near Elder",  note:"Do 3-6 filler actions while pot heats (~5 ticks)"});
MERGE (:Step {id:"p3s6", order:6, action:"PICKUP",             arg1:"<pot_uuid>",    note:"Only after stove/pot description contains 'hot'"});

MATCH (s:Step) WHERE s.id STARTS WITH "p3" MATCH (p:Phase {id:"phase3"}) MERGE (s)-[:BELONGS_TO]->(p);

MATCH (s1:Step {id:"p3s1"}),(s2:Step {id:"p3s2"}) MERGE (s1)-[:NEXT_STEP]->(s2);
MATCH (s2:Step {id:"p3s2"}),(s3:Step {id:"p3s3"}) MERGE (s2)-[:NEXT_STEP]->(s3);
MATCH (s3:Step {id:"p3s3"}),(s4:Step {id:"p3s4"}) MERGE (s3)-[:NEXT_STEP]->(s4);
MATCH (s4:Step {id:"p3s4"}),(s5:Step {id:"p3s5"}) MERGE (s4)-[:NEXT_STEP]->(s5);
MATCH (s5:Step {id:"p3s5"}),(s6:Step {id:"p3s6"}) MERGE (s5)-[:NEXT_STEP]->(s6);

MATCH (s:Step {id:"p3s1"}),(a:ActionType {name:"TELEPORT_TO_OBJECT"})   MERGE (s)-[:USES]->(a);
MATCH (s:Step {id:"p3s2"}),(a:ActionType {name:"OPEN"})                 MERGE (s)-[:USES]->(a);
MATCH (s:Step {id:"p3s3"}),(a:ActionType {name:"ACTIVATE"})             MERGE (s)-[:USES]->(a);
MATCH (s:Step {id:"p3s4"}),(a:ActionType {name:"PUT"})                  MERGE (s)-[:USES]->(a);
MATCH (s:Step {id:"p3s5"}),(a:ActionType {name:"TELEPORT_TO_LOCATION"}) MERGE (s)-[:USES]->(a);
MATCH (s:Step {id:"p3s6"}),(a:ActionType {name:"PICKUP"})               MERGE (s)-[:USES]->(a);

MATCH (s:Step {id:"p3s1"}),(o:GameObject {name:"Stove"})    MERGE (s)-[:TARGETS]->(o);
MATCH (s:Step {id:"p3s2"}),(o:GameObject {name:"Stove"})    MERGE (s)-[:TARGETS]->(o);
MATCH (s:Step {id:"p3s3"}),(o:GameObject {name:"Stove"})    MERGE (s)-[:TARGETS]->(o);
MATCH (s:Step {id:"p3s4"}),(o:GameObject {name:"Pot"})      MERGE (s)-[:TARGETS]->(o);
MATCH (s:Step {id:"p3s5"}),(l:Location {name:"Near Elder"}) MERGE (s)-[:TARGETS]->(l);
MATCH (s:Step {id:"p3s6"}),(o:GameObject {name:"Pot"})      MERGE (s)-[:TARGETS]->(o);

MATCH (s:Step {id:"p3s2"}),(st:State {name:"stove_open"})   MERGE (s)-[:PRODUCES]->(st);
MATCH (s:Step {id:"p3s3"}),(st:State {name:"stove_active"}) MERGE (s)-[:PRODUCES]->(st);
MATCH (s:Step {id:"p3s4"}),(st:State {name:"warm_pot"})     MERGE (s)-[:PRODUCES]->(st);
MATCH (s:Step {id:"p3s6"}),(st:State {name:"hot_pot"})      MERGE (s)-[:REQUIRES]->(st);

// -------------------------------------------------------------
// 9. STEPS — Phase 4: Deliver to Elder
// -------------------------------------------------------------
MERGE (:Step {id:"p4s1", order:1, action:"TELEPORT_TO_LOCATION", arg1:"Near Elder",        note:""});
MERGE (:Step {id:"p4s2", order:2, action:"ROTATE_DIRECTION",     arg1:"west",              note:"Face the Elder directly"});
MERGE (:Step {id:"p4s3", order:3, action:"PUT",                  arg1:"<hot_pot_uuid>",    arg2:"<elder_uuid>", note:"Give hot pot to Elder"});
MERGE (:Step {id:"p4s4", order:4, action:"TALK",                 arg1:"<elder_uuid>",      note:""});
MERGE (:Step {id:"p4s5", order:5, action:"CHOSEN_DIALOG_OPTION", arg1:"1",                 note:"How's your meal?"});
MERGE (:Step {id:"p4s6", order:6, action:"CHOSEN_DIALOG_OPTION", arg1:"1",                 note:"Enjoy your meal — Elder drops key"});
MERGE (:Step {id:"p4s7", order:7, action:"PICKUP",               arg1:"<key_uuid>",        note:"Key dropped on floor by Elder"});

MATCH (s:Step) WHERE s.id STARTS WITH "p4" MATCH (p:Phase {id:"phase4"}) MERGE (s)-[:BELONGS_TO]->(p);

MATCH (s1:Step {id:"p4s1"}),(s2:Step {id:"p4s2"}) MERGE (s1)-[:NEXT_STEP]->(s2);
MATCH (s2:Step {id:"p4s2"}),(s3:Step {id:"p4s3"}) MERGE (s2)-[:NEXT_STEP]->(s3);
MATCH (s3:Step {id:"p4s3"}),(s4:Step {id:"p4s4"}) MERGE (s3)-[:NEXT_STEP]->(s4);
MATCH (s4:Step {id:"p4s4"}),(s5:Step {id:"p4s5"}) MERGE (s4)-[:NEXT_STEP]->(s5);
MATCH (s5:Step {id:"p4s5"}),(s6:Step {id:"p4s6"}) MERGE (s5)-[:NEXT_STEP]->(s6);
MATCH (s6:Step {id:"p4s6"}),(s7:Step {id:"p4s7"}) MERGE (s6)-[:NEXT_STEP]->(s7);

MATCH (s:Step {id:"p4s1"}),(a:ActionType {name:"TELEPORT_TO_LOCATION"}) MERGE (s)-[:USES]->(a);
MATCH (s:Step {id:"p4s2"}),(a:ActionType {name:"ROTATE_DIRECTION"})     MERGE (s)-[:USES]->(a);
MATCH (s:Step {id:"p4s3"}),(a:ActionType {name:"PUT"})                  MERGE (s)-[:USES]->(a);
MATCH (s:Step {id:"p4s4"}),(a:ActionType {name:"TALK"})                 MERGE (s)-[:USES]->(a);
MATCH (s:Step {id:"p4s5"}),(a:ActionType {name:"CHOSEN_DIALOG_OPTION"}) MERGE (s)-[:USES]->(a);
MATCH (s:Step {id:"p4s6"}),(a:ActionType {name:"CHOSEN_DIALOG_OPTION"}) MERGE (s)-[:USES]->(a);
MATCH (s:Step {id:"p4s7"}),(a:ActionType {name:"PICKUP"})               MERGE (s)-[:USES]->(a);

MATCH (s:Step {id:"p4s1"}),(l:Location {name:"Near Elder"})  MERGE (s)-[:TARGETS]->(l);
MATCH (s:Step {id:"p4s3"}),(o:GameObject {name:"Elder"})     MERGE (s)-[:TARGETS]->(o);
MATCH (s:Step {id:"p4s4"}),(o:GameObject {name:"Elder"})     MERGE (s)-[:TARGETS]->(o);
MATCH (s:Step {id:"p4s7"}),(o:GameObject {name:"Key"})       MERGE (s)-[:TARGETS]->(o);

MATCH (s:Step {id:"p4s3"}),(st:State {name:"hot_pot"})         MERGE (s)-[:REQUIRES]->(st);
MATCH (s:Step {id:"p4s7"}),(st:State {name:"key_in_inventory"}) MERGE (s)-[:PRODUCES]->(st);

// -------------------------------------------------------------
// 10. STEPS — Phase 5: Exit through front door
// -------------------------------------------------------------
MERGE (:Step {id:"p5s1", order:1, action:"TELEPORT_TO_LOCATION", arg1:"Front Door", note:"Teleport to (23,25), just inside front door"});
MERGE (:Step {id:"p5s2", order:2, action:"ROTATE_DIRECTION",     arg1:"south",      note:"Face the front door"});
MERGE (:Step {id:"p5s3", order:3, action:"OPEN",                 arg1:"<front_door_uuid>", note:"Key in inventory auto-unlocks. desc: 'closed locked door'"});
MERGE (:Step {id:"p5s4", order:4, action:"MOVE_DIRECTION",       arg1:"south",      note:"Step to (23,26) = outside → tutorial complete!"});

MATCH (s:Step) WHERE s.id STARTS WITH "p5" MATCH (p:Phase {id:"phase5"}) MERGE (s)-[:BELONGS_TO]->(p);

MATCH (s1:Step {id:"p5s1"}),(s2:Step {id:"p5s2"}) MERGE (s1)-[:NEXT_STEP]->(s2);
MATCH (s2:Step {id:"p5s2"}),(s3:Step {id:"p5s3"}) MERGE (s2)-[:NEXT_STEP]->(s3);
MATCH (s3:Step {id:"p5s3"}),(s4:Step {id:"p5s4"}) MERGE (s3)-[:NEXT_STEP]->(s4);

MATCH (s:Step {id:"p5s1"}),(a:ActionType {name:"TELEPORT_TO_LOCATION"}) MERGE (s)-[:USES]->(a);
MATCH (s:Step {id:"p5s2"}),(a:ActionType {name:"ROTATE_DIRECTION"})     MERGE (s)-[:USES]->(a);
MATCH (s:Step {id:"p5s3"}),(a:ActionType {name:"OPEN"})                 MERGE (s)-[:USES]->(a);
MATCH (s:Step {id:"p5s4"}),(a:ActionType {name:"MOVE_DIRECTION"})       MERGE (s)-[:USES]->(a);

MATCH (s:Step {id:"p5s1"}),(l:Location {name:"Front Door"})    MERGE (s)-[:TARGETS]->(l);
MATCH (s:Step {id:"p5s3"}),(o:GameObject {name:"FrontDoor"})   MERGE (s)-[:TARGETS]->(o);

MATCH (s:Step {id:"p5s3"}),(st:State {name:"key_in_inventory"}) MERGE (s)-[:REQUIRES]->(st);
MATCH (s:Step {id:"p5s3"}),(st:State {name:"door_unlocked"})    MERGE (s)-[:PRODUCES]->(st);

// Phase 境界: p1の最後→p2の最初
MATCH (s5:Step {id:"p1s5"}),(s1:Step {id:"p2s1"}) MERGE (s5)-[:NEXT_STEP]->(s1);
MATCH (s7:Step {id:"p2s7"}),(s1:Step {id:"p3s1"}) MERGE (s7)-[:NEXT_STEP]->(s1);
MATCH (s6:Step {id:"p3s6"}),(s1:Step {id:"p4s1"}) MERGE (s6)-[:NEXT_STEP]->(s1);
MATCH (s7:Step {id:"p4s7"}),(s1:Step {id:"p5s1"}) MERGE (s7)-[:NEXT_STEP]->(s1);

// -------------------------------------------------------------
// 11. RULES & ERROR PATTERNS
// -------------------------------------------------------------
MERGE (:Rule {id:"rule0", title:"READ YOUR OBSERVATION JSON BEFORE ACTING",
    summary:"Check is_in_dialog; use chosen_dialog_option_int in dialog, action outside"});
MERGE (:Rule {id:"rule1", title:"JSON FORMAT: NEVER BREAK IT",
    summary:"Entire response must be one valid JSON. Never output bare {}"});
MERGE (:Rule {id:"rule2", title:"DIALOGS: CORRECT OUTPUT FORMAT",
    summary:"In dialog → chosen_dialog_option_int. Not in dialog → action"});
MERGE (:Rule {id:"rule3", title:"COOKING: OPEN + ACTIVATE + PUT + WAIT",
    summary:"Pot heats over time (~5 ticks). Do other actions while waiting. Do NOT use USE action."});
MERGE (:Rule {id:"rule4", title:"MUSHROOMS GO INSIDE THE POT BEFORE COOKING",
    summary:"PUT mushrooms INTO pot before heating. Fridge has 1 pot + 2 mushrooms."});
MERGE (:Rule {id:"rule5", title:"THE ELDER ONLY ACCEPTS A HOT MEAL",
    summary:"Warm or cold pot is rejected. Verify 'hot pot' in inventory before delivering."});
MERGE (:Rule {id:"rule6", title:"DELIVERING TO THE ELDER: EXACT SEQUENCE",
    summary:"TELEPORT → ROTATE west → PUT hot_pot → TALK → dialog×2 → PICKUP key"});
MERGE (:Rule {id:"rule7", title:"TRACK YOUR INVENTORY",
    summary:"Fridge has exactly one pot and two mushrooms. Once taken it is empty."});
MERGE (:Rule {id:"rule8", title:"EXIT: USE THE FRONT DOOR (SOUTH END)",
    summary:"Front door uuid≈44287, desc='closed locked door'. OPEN auto-uses key."});
MERGE (:Rule {id:"rule9", title:"DO NOT ENTER AIMLESS TELEPORT LOOPS",
    summary:"After 3+ failed teleports with no progress, execute next step from critical path."});

// Error Patterns
MERGE (:ErrorPattern {id:"ep1", description:"Outputting {} in dialog mode → 3-5 consecutive JSON parse errors"});
MERGE (:ErrorPattern {id:"ep2", description:"Malformed JSON → ERROR: Could not parse → wasted step"});
MERGE (:ErrorPattern {id:"ep3", description:"Thinking cooking is instant — pot needs ~5 game ticks after PUT"});
MERGE (:ErrorPattern {id:"ep4", description:"Heating an empty pot — Elder requires cooked mushroom meal"});
MERGE (:ErrorPattern {id:"ep5", description:"Giving a warm or cold pot — Elder rejects it"});
MERGE (:ErrorPattern {id:"ep6", description:"PUT to Elder fails silently because Elder is not directly in front"});
MERGE (:ErrorPattern {id:"ep7", description:"Going back to fridge after taking the pot expecting a new pot"});
MERGE (:ErrorPattern {id:"ep8", description:"Looping at internal doors (uuid≈5789) which do NOT lead outside"});
MERGE (:ErrorPattern {id:"ep9", description:"Aimless TELEPORT_TO_OBJECT loops: bed, floor, table with no progress"});

// Rule → ErrorPattern
MATCH (r:Rule {id:"rule0"}),(e:ErrorPattern {id:"ep1"}) MERGE (r)-[:HAS_ERROR]->(e);
MATCH (r:Rule {id:"rule1"}),(e:ErrorPattern {id:"ep2"}) MERGE (r)-[:HAS_ERROR]->(e);
MATCH (r:Rule {id:"rule2"}),(e:ErrorPattern {id:"ep1"}) MERGE (r)-[:HAS_ERROR]->(e);
MATCH (r:Rule {id:"rule3"}),(e:ErrorPattern {id:"ep3"}) MERGE (r)-[:HAS_ERROR]->(e);
MATCH (r:Rule {id:"rule4"}),(e:ErrorPattern {id:"ep4"}) MERGE (r)-[:HAS_ERROR]->(e);
MATCH (r:Rule {id:"rule5"}),(e:ErrorPattern {id:"ep5"}) MERGE (r)-[:HAS_ERROR]->(e);
MATCH (r:Rule {id:"rule6"}),(e:ErrorPattern {id:"ep6"}) MERGE (r)-[:HAS_ERROR]->(e);
MATCH (r:Rule {id:"rule7"}),(e:ErrorPattern {id:"ep7"}) MERGE (r)-[:HAS_ERROR]->(e);
MATCH (r:Rule {id:"rule8"}),(e:ErrorPattern {id:"ep8"}) MERGE (r)-[:HAS_ERROR]->(e);
MATCH (r:Rule {id:"rule9"}),(e:ErrorPattern {id:"ep9"}) MERGE (r)-[:HAS_ERROR]->(e);

// Rule → Phase
MATCH (r:Rule {id:"rule0"}),(p:Phase) MERGE (r)-[:GOVERNS]->(p);
MATCH (r:Rule {id:"rule2"}),(p:Phase {id:"phase1"}) MERGE (r)-[:GOVERNS]->(p);
MATCH (r:Rule {id:"rule2"}),(p:Phase {id:"phase4"}) MERGE (r)-[:GOVERNS]->(p);
MATCH (r:Rule {id:"rule3"}),(p:Phase {id:"phase3"}) MERGE (r)-[:GOVERNS]->(p);
MATCH (r:Rule {id:"rule4"}),(p:Phase {id:"phase2"}) MERGE (r)-[:GOVERNS]->(p);
MATCH (r:Rule {id:"rule5"}),(p:Phase {id:"phase4"}) MERGE (r)-[:GOVERNS]->(p);
MATCH (r:Rule {id:"rule6"}),(p:Phase {id:"phase4"}) MERGE (r)-[:GOVERNS]->(p);
MATCH (r:Rule {id:"rule7"}),(p:Phase {id:"phase2"}) MERGE (r)-[:GOVERNS]->(p);
MATCH (r:Rule {id:"rule8"}),(p:Phase {id:"phase5"}) MERGE (r)-[:GOVERNS]->(p);

// ErrorPattern → Step (どのステップでエラーが起きやすいか)
MATCH (e:ErrorPattern {id:"ep1"}),(s:Step {id:"p1s4"}) MERGE (e)-[:OCCURS_AT]->(s);
MATCH (e:ErrorPattern {id:"ep1"}),(s:Step {id:"p4s5"}) MERGE (e)-[:OCCURS_AT]->(s);
MATCH (e:ErrorPattern {id:"ep3"}),(s:Step {id:"p3s6"}) MERGE (e)-[:OCCURS_AT]->(s);
MATCH (e:ErrorPattern {id:"ep4"}),(s:Step {id:"p3s4"}) MERGE (e)-[:OCCURS_AT]->(s);
MATCH (e:ErrorPattern {id:"ep5"}),(s:Step {id:"p4s3"}) MERGE (e)-[:OCCURS_AT]->(s);
MATCH (e:ErrorPattern {id:"ep6"}),(s:Step {id:"p4s3"}) MERGE (e)-[:OCCURS_AT]->(s);
MATCH (e:ErrorPattern {id:"ep8"}),(s:Step {id:"p5s3"}) MERGE (e)-[:OCCURS_AT]->(s);

// =============================================================
// VERIFICATION QUERIES (run separately in Neo4j Browser)
// =============================================================
// フェーズ順序確認
// MATCH p = (:Phase)-[:NEXT*]->(:Phase) RETURN p
//
// 全ステップをフェーズ順に取得
// MATCH (s:Step)-[:BELONGS_TO]->(p:Phase)
// RETURN p.name, s.order, s.action, s.arg1, s.arg2, s.note
// ORDER BY p.order, s.order
//
// 状態遷移
// MATCH path = (:State)-[:TRANSITIONS_TO*]->(:State) RETURN path
//
// エラーパターン一覧
// MATCH (r:Rule)-[:HAS_ERROR]->(e:ErrorPattern) RETURN r.id, r.title, e.description
//
// Phase3のルールとエラー
// MATCH (r:Rule)-[:GOVERNS]->(p:Phase {id:"phase3"})-[:NEXT*0..]->(p2:Phase)
// OPTIONAL MATCH (r)-[:HAS_ERROR]->(e:ErrorPattern)
// RETURN r.id, r.title, e.description
