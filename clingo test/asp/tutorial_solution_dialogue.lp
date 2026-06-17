% =====================================
% Time Horizon
% =====================================

#const h=24.
time(0..h).
step(0..h-1).

% =====================================
% Node and Type Declarations
% =====================================

has_type(self,agent).

has_type(elder,object).
has_type(door_uuid,object).
has_type(key,object).
has_type(pot,object).
has_type(shroom,object).
has_type(stove,object).
has_type(fridge,object).

has_type(room,object).



% =====================================
% Global Predicates 
% =====================================

npc(elder).

door(door_uuid).

width(door_uuid,50).

item(key).
item(pot).
item(shroom).

appliance(stove).

container(pot).
container(fridge).
container(stove).

place(room).
place(door_uuid).
place(stove).
place(fridge).
place(elder).

% =====================================
% Initial state
% =====================================

% Fluent Predicates

holds(closed(door_uuid),0).
holds(locked(door_uuid),0).

holds(closed(fridge),0).

holds(off(stove),0).
holds(closed(stove),0).

holds(cold(pot),0). 

holds(next_to(self,room),0).

% Fluent Relations

holds(contains(fridge,pot),0).

holds(contains(pot,shroom),0).

holds(has(elder,key),0). 

% =====================================
% Query mode
% Uncomment exactly one
% =====================================

% mode(executable).
% mode(simulate).
mode(plan).

% =====================================
% Action vocabulary
% =====================================

has_type(nop,action).

has_type(activate(A,Ap),action) :- 
    has_type(A,agent), 
    has_type(Ap,object), 
    
    appliance(Ap).

has_type(deactivate(A,Ap),action) :- 
    has_type(A,agent), 
    has_type(Ap,object), 
    
    appliance(Ap).

has_type(move(A,P),action) :- 
    has_type(A,agent), 
    has_type(P,object), 
    
    place(P).

has_type(exit_room(A),action) :-
    has_type(A,agent).

has_type(open(A,D),action) :- 
    has_type(A,agent), 
    has_type(D,object), 
    
    door(D).

has_type(open(A,C),action) :- 
    has_type(A,agent), 
    has_type(C,object), 
    
    container(C).

has_type(close(A,D),action) :- 
    has_type(A,agent), 
    has_type(D,object), 
    
    door(D).

has_type(take(A,I,C),action) :- 
    has_type(A,agent), 
    has_type(I,object),
    has_type(C,object), 
    
    item(I),
    container(C).

has_type(take(A,I,N),action) :- 
    has_type(A,agent), 
    has_type(I,object),
    has_type(N,object), 
    
    item(I),
    npc(N).

has_type(put(A,I,C),action) :- 
    has_type(A,agent), 
    has_type(I,object),
    has_type(C,object), 
    
    item(I),
    container(C).

has_type(give(A,I,N),action) :- 
    has_type(A,agent), 
    has_type(I,object),
    has_type(N,object), 
    
    item(I),
    npc(N).


has_type(talk(A,N),action) :- 
    has_type(A,agent), 
    has_type(N,object), 
    
    npc(N).

has_type(choose_dialog(A,N,Opt),action) :-
    has_type(A,agent),
    has_type(N,object),

    npc(N),
    dialog_option(N,Opt).

dialog_option(elder,ask_help).
dialog_option(elder,ack_help).
dialog_option(elder,ask_meal_done).
dialog_option(elder,ack_key).

dialog_action(choose_dialog(A,N,Opt)) :-
    has_type(choose_dialog(A,N,Opt),action).

% =====================================
% Fixed actions for simulate mode
% =====================================

happens(move(self,fridge),0).
happens(open(self,fridge),1).
happens(take(self,pot,fridge),2).
happens(move(self,stove),3).
happens(activate(self,stove),4).
happens(open(self,stove),5).
happens(put(self,pot,stove),6).
happens(nop,7).
happens(nop,8).
happens(take(self,pot,stove),9).
happens(move(self,elder),10).
happens(give(self,pot,elder),11).
happens(move(self,door_uuid),12).
happens(open(self,door_uuid),13).


% In simulate mode, use the fixed action sequence.
occurs(X,T) :-
    step(T),
    mode(simulate),
    happens(X,T).
    

% In plan mode, choose exactly one action per step.
1 { occurs(A,T) : has_type(A,action) } 1 :-
    mode(plan),
    step(T).

% In executable mode, no actions occur.

% =====================================
% Action Conditions
% =====================================

can_do(nop,T) :-
    step(T),
    not holds(in_dialog(self,_,_),T).

% movement
can_do(move(A,P),T) :-
    step(T),

    has_type(A,agent),
    has_type(P,object),

    place(P),
    not holds(in_dialog(A,_,_),T).

can_do(exit_room(A),T) :-
    step(T),

    has_type(A,agent),

    holds(next_to(A,door_uuid),T),
    holds(open(door_uuid),T),
    not holds(in_dialog(A,_,_),T).


% opening
% doors that are not locked
can_do(open(A,D),T) :-
    step(T),

    has_type(A,agent),
    has_type(D,object),

    door(D),
    holds(next_to(A,D),T),
    holds(closed(D),T),
    not holds(locked(D),T),
    not holds(in_dialog(A,_,_),T).

% doors that are locked
can_do(open(A,D),T) :-
    step(T),

    has_type(A,agent),
    has_type(D,object),

    door(D),
    holds(next_to(A,D),T),
    holds(closed(D),T),
    holds(locked(D),T),
    holds(has(A,key),T),
    not holds(in_dialog(A,_,_),T).

% containers that are closed
can_do(open(A,C),T) :-
    step(T),

    has_type(A,agent),
    has_type(C,object),

    container(C),
    holds(next_to(A,C),T),
    holds(closed(C),T),
    not holds(in_dialog(A,_,_),T).

% containers that are open
can_do(close(A,C),T) :-
    step(T),

    has_type(A,agent),
    has_type(C,object),

    container(C),
    holds(next_to(A,C),T),
    holds(open(C),T),
    not holds(in_dialog(A,_,_),T).
    
    
% activating/deactivating appliances
can_do(activate(A,Ap),T) :-
    step(T),

    has_type(A,agent),
    has_type(Ap,object),

    appliance(Ap),
    holds(next_to(A,Ap),T),
    holds(off(Ap),T),
    not holds(in_dialog(A,_,_),T).
    
can_do(deactivate(A,Ap),T) :-
    step(T),

    has_type(A,agent),
    has_type(Ap,object),

    appliance(Ap),
    holds(next_to(A,Ap),T),
    holds(on(Ap),T),
    not holds(in_dialog(A,_,_),T).

% taking items from/putting items in containers
can_do(take(A,I,C),T) :-
    step(T),

    has_type(A,agent),
    has_type(I,object),
    has_type(C,object),

    item(I),
    container(C),
    
    holds(next_to(A,C),T),
    holds(contains(C,I),T),
    holds(open(C),T),
    not holds(in_dialog(A,_,_),T).

can_do(put(A,I,C),T) :-
    step(T),

    has_type(A,agent),
    has_type(I,object),
    has_type(C,object),

    item(I),
    container(C),
    
    holds(next_to(A,C),T),
    holds(has(A,I),T),
    holds(open(C),T),
    not holds(in_dialog(A,_,_),T).
    
% taking items from/givng items to NPCs.
can_do(take(A,I,N),T) :-
    step(T),

    has_type(A,agent),
    has_type(I,object),
    has_type(N,object),

    item(I),
    npc(N),
    
    holds(next_to(A,N),T),
    holds(has(N,I),T),
    holds(offers(N,I),T),
    not holds(in_dialog(A,_,_),T).

can_do(give(A,I,N),T) :-
    step(T),

    has_type(A,agent),
    has_type(I,object),
    has_type(N,object),

    item(I),
    npc(N),
    
    holds(next_to(A,N),T),
    holds(has(A,I),T),
    not holds(in_dialog(A,_,_),T). 

% talking to NPCs

can_do(talk(A,N),T) :-
    step(T),

    has_type(A,agent),
    has_type(N,object),

    npc(N),
    
    holds(next_to(A,N),T),
    not holds(in_dialog(A,_,_),T).

can_do(choose_dialog(A,N,Opt),T) :-
    step(T),

    has_type(A,agent),
    has_type(N,object),

    npc(N),
    dialog_option(N,Opt),
    holds(in_dialog(A,N,State),T),
    dialog_transition(N,State,Opt,_).

dialog_transition(elder,initial,ask_help,meal_hint).
dialog_transition(elder,meal_hint,ack_help,closed).
dialog_transition(elder,post_meal,ask_meal_done,key_hint).
dialog_transition(elder,key_hint,ack_key,closed).

:- occurs(A,T), holds(in_dialog(self,_,_),T), not dialog_action(A).

% =====================================
% Action effects
% Failed actions are allowed and do nothing
% =====================================

% opening/closing
initiates(open(A,CD), open(CD), T) :-
    occurs(open(A,CD),T),
    can_do(open(A,CD),T).

terminates(open(A,CD), closed(CD), T) :-
    occurs(open(A,CD),T),
    can_do(open(A,CD),T).

initiates(close(A,CD), closed(CD), T) :-
    occurs(close(A,CD),T),
    can_do(close(A,CD),T).

terminates(close(A,CD), open(CD), T) :-
    occurs(close(A,CD),T),
    can_do(close(A,CD),T).

% teleporting/movement:
initiates(move(A,P1), next_to(A,P1), T) :-
    occurs(move(A,P1),T),
    can_do(move(A,P1),T).

terminates(move(A,P1), next_to(A,P2), T) :-
    occurs(move(A,P1),T),
    holds(next_to(A,P2),T),
    P1 != P2,
    can_do(move(A,P1),T).

initiates(exit_room(A), outside(A), T) :-
    occurs(exit_room(A),T),
    can_do(exit_room(A),T).

terminates(exit_room(A), next_to(A,P), T) :-
    occurs(exit_room(A),T),
    holds(next_to(A,P),T),
    can_do(exit_room(A),T).

% activating/deactivating
initiates(activate(A,Ap), on(Ap), T) :-
    occurs(activate(A,Ap),T),
    can_do(activate(A,Ap),T).

terminates(activate(A,Ap), off(Ap), T) :-
    occurs(activate(A,Ap),T),
    can_do(activate(A,Ap),T).

initiates(deactivate(A,Ap), off(Ap), T) :-
    occurs(deactivate(A,Ap),T),
    can_do(deactivate(A,Ap),T).

terminates(deactivate(A,Ap), on(Ap), T) :-
    occurs(deactivate(A,Ap),T),
    can_do(deactivate(A,Ap),T).

% taking/putting (containers)
initiates(take(A,I,C), has(A,I), T) :-
    occurs(take(A,I,C),T),
    can_do(take(A,I,C),T).

terminates(take(A,I,C), contains(C,I), T) :-
    occurs(take(A,I,C),T),
    can_do(take(A,I,C),T).
    
initiates(put(A,I,C), contains(C,I), T) :-
    occurs(put(A,I,C),T),
    can_do(put(A,I,C),T).

terminates(put(A,I,C), has(A,I), T) :-
    occurs(put(A,I,C),T),
    can_do(put(A,I,C),T).
    
% taking/giving (characters)
initiates(take(A,I,N), has(A,I), T) :-
    occurs(take(A,I,N),T),
    can_do(take(A,I,N),T).

terminates(take(A,I,N), has(N,I), T) :-
    occurs(take(A,I,N),T),
    can_do(take(A,I,N),T).   


initiates(give(A,I,N), has(N,I), T) :-
    occurs(give(A,I,N),T),
    can_do(give(A,I,N),T).

terminates(give(A,I,N), has(A,I), T) :-
    occurs(give(A,I,N),T),
    can_do(give(A,I,N),T).
     
% talking/dialogue
initiates(talk(A,N), in_dialog(A,N,post_meal), T) :-
    occurs(talk(A,N),T),
    can_do(talk(A,N),T),
    holds(has(N,pot),T),
    holds(hot(pot),T).

initiates(talk(A,N), in_dialog(A,N,initial), T) :-
    occurs(talk(A,N),T),
    can_do(talk(A,N),T),
    not holds(has(N,pot),T).

initiates(choose_dialog(A,N,Opt), in_dialog(A,N,NextState), T) :-
    occurs(choose_dialog(A,N,Opt),T),
    can_do(choose_dialog(A,N,Opt),T),
    dialog_transition(N,_,Opt,NextState),
    NextState != closed.

terminates(choose_dialog(A,N,Opt), in_dialog(A,N,State), T) :-
    occurs(choose_dialog(A,N,Opt),T),
    can_do(choose_dialog(A,N,Opt),T),
    dialog_transition(N,State,Opt,_).

initiates(choose_dialog(self,elder,ask_help), knows_request(self,elder), T) :-
    occurs(choose_dialog(self,elder,ask_help),T),
    can_do(choose_dialog(self,elder,ask_help),T).

initiates(choose_dialog(self,elder,ask_meal_done), offers(elder,key), T) :-
    occurs(choose_dialog(self,elder,ask_meal_done),T),
    can_do(choose_dialog(self,elder,ask_meal_done),T),
    holds(has(elder,pot),T),
    holds(hot(pot),T),
    holds(contains(pot,shroom),T).


% nop has no direct effects

% =====================================
% Exogenous effects
% =====================================

    
% stove heats items
exo_initiates(hot(I), T) :-
    has_type(I, object),

    item(I),

    holds(very_warm(I),T),
    holds(contains(stove,I),T),
    holds(on(stove),T).

exo_terminates(very_warm(I), T) :-
    has_type(I, object),

    item(I),

    holds(very_warm(I),T),
    holds(contains(stove,I),T),
    holds(on(stove),T).


exo_initiates(very_warm(I), T) :-
    has_type(I, object),

    item(I),

    holds(warm(I),T),
    holds(contains(stove,I),T),
    holds(on(stove),T).

exo_terminates(warm(I), T) :-
    has_type(I, object),

    item(I),

    holds(warm(I),T),
    holds(contains(stove,I),T),
    holds(on(stove),T).


exo_initiates(warm(I), T) :-
    has_type(I, object),

    item(I),

    holds(lukewarm(I),T),
    holds(contains(stove,I),T),
    holds(on(stove),T).

exo_terminates(lukewarm(I), T) :-
    has_type(I, object),

    item(I),

    holds(lukewarm(I),T),
    holds(contains(stove,I),T),
    holds(on(stove),T).


exo_initiates(lukewarm(I), T) :-
    has_type(I, object),

    item(I),

    holds(cool(I),T),
    holds(contains(stove,I),T),
    holds(on(stove),T).

exo_terminates(cool(I), T) :-
    has_type(I, object),

    item(I),

    holds(cool(I),T),
    holds(contains(stove,I),T),
    holds(on(stove),T).
    

exo_initiates(cool(I), T) :-
    has_type(I, object),

    item(I),

    holds(cold(I),T),
    holds(contains(stove,I),T),
    holds(on(stove),T).

exo_terminates(cold(I), T) :-
    has_type(I, object),

    item(I),

    holds(cold(I),T),
    holds(contains(stove,I),T),
    holds(on(stove),T).


% =====================================
% Unified inertia
% =====================================

holds(F,T+1) :-
    step(T),
    initiates(_,F,T).

holds(F,T+1) :-
    step(T),
    exo_initiates(F,T).

holds(F,T+1) :-
    step(T),
    holds(F,T),
    not clipped(F,T).

clipped(F,T) :-
    terminates(_,F,T).

clipped(F,T) :-
    exo_terminates(F,T).

% =====================================
% State constraints
% =====================================

:- holds(open(D),T), holds(closed(D),T).
:- holds(cold(S),T), holds(cool(S),T).
:- holds(cold(S),T), holds(lukewarm(S),T).
:- holds(cold(S),T), holds(warm(S),T).
:- holds(cold(S),T), holds(hot(S),T).
:- holds(cool(S),T), holds(lukewarm(S),T).
:- holds(cool(S),T), holds(warm(S),T).
:- holds(cool(S),T), holds(hot(S),T).
:- holds(lukewarm(S),T), holds(warm(S),T).
:- holds(lukewarm(S),T), holds(very_warm(S),T).
:- holds(lukewarm(S),T), holds(hot(S),T).
:- holds(warm(S),T), holds(very_warm(S),T).
:- holds(warm(S),T), holds(hot(S),T).
:- holds(very_warm(S),T), holds(hot(S),T).
:- holds(next_to(A,P1),T), holds(next_to(A,P2),T), P1 != P2.
:- holds(in_dialog(A,N,S1),T), holds(in_dialog(A,N,S2),T), S1 != S2.

% =====================================
% Goal
% =====================================

goal_reached :-
    holds(open(door_uuid),h),
    holds(has(self,key),h),
    holds(outside(self),h),
    talked_to_elder_1,
    talked_to_elder_2.

:- mode(plan), not goal_reached.

% Subgoals

talked_to_elder_1 :-
    holds(knows_request(self,elder),T).


talked_to_elder_2 :-
    holds(offers(elder,key),T).

% =====================================
% Optimization
% Prefer fewer non-nop actions
% Prefer executable actions
% =====================================

cost(T) :-
    occurs(X,T),
    X != nop.

bad(T) :-
    occurs(X,T),
    not can_do(X,T).

% highest priority: avoid failed actions
#minimize { 10@3,T : bad(T) }.

  

% next: minimize number of non-nop actions
#minimize { 1@2,T : cost(T) }.

  

% finally: among tied plans, prefer nops later
#minimize { (h-T)@1,T : occurs(nop,T) }.

% =====================================
% Mode-specific output
% =====================================

% executable mode
executable_at(X,T) :-
    mode(executable),
    can_do(X,T).

% simulate mode
sim_action(T,X) :-
    mode(simulate),
    occurs(X,T).

sim_holds(F,T) :-
    mode(simulate),
    holds(F,T).

% optionally restrict simulate output to final state only:
% sim_final(F) :- mode(simulate), holds(F,h).

% plan mode
plan_step(T,X) :-
    mode(plan),
    occurs(X,T).

plan_final(F) :-
    mode(plan),
    holds(F,h).

% =====================================
% Show only the mode-specific view
% =====================================

#show occurs/2.
% #show executable_at/2.
% #show sim_action/2.
% #show sim_holds/2.
% #show plan_step/2.
% #show plan_final/1.
#show goal_reached/0.
