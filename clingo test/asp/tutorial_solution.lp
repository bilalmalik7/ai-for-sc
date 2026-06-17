% =====================================
% Time Horizon
% =====================================

#const h=18.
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
    step(T).

% movement
can_do(move(A,P),T) :-
    step(T),

    has_type(A,agent),
    has_type(P,object),

    place(P).


% opening
% doors that are not locked
can_do(open(A,D),T) :-
    step(T),

    has_type(A,agent),
    has_type(D,object),

    door(D),
    holds(next_to(A,D),T),
    holds(closed(D),T),
    not holds(locked(D),T).

% doors that are locked
can_do(open(A,D),T) :-
    step(T),

    has_type(A,agent),
    has_type(D,object),

    door(D),
    holds(next_to(A,D),T),
    holds(closed(D),T),
    holds(locked(D),T),
    holds(has(A,key),T).

% containers that are closed
can_do(open(A,C),T) :-
    step(T),

    has_type(A,agent),
    has_type(C,object),

    container(C),
    holds(next_to(A,C),T),
    holds(closed(C),T).

% containers that are open
can_do(close(A,C),T) :-
    step(T),

    has_type(A,agent),
    has_type(C,object),

    container(C),
    holds(next_to(A,C),T),
    holds(open(C),T).
    
    
% activating/deactivating appliances
can_do(activate(A,Ap),T) :-
    step(T),

    has_type(A,agent),
    has_type(Ap,object),

    appliance(Ap),
    holds(next_to(A,Ap),T),
    holds(off(Ap),T).
    
can_do(deactivate(A,Ap),T) :-
    step(T),

    has_type(A,agent),
    has_type(Ap,object),

    appliance(Ap),
    holds(next_to(A,Ap),T),
    holds(on(Ap),T).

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
    holds(open(C),T).

can_do(put(A,I,C),T) :-
    step(T),

    has_type(A,agent),
    has_type(I,object),
    has_type(C,object),

    item(I),
    container(C),
    
    holds(next_to(A,C),T),
    holds(has(A,I),T),
    holds(open(C),T).
    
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
    holds(offers(N,I),T).

can_do(give(A,I,N),T) :-
    step(T),

    has_type(A,agent),
    has_type(I,object),
    has_type(N,object),

    item(I),
    npc(N),
    
    holds(next_to(A,N),T),
    holds(has(A,I),T). 

% talking to NPCs

can_do(talk(A,N),T) :-
    step(T),

    has_type(A,agent),
    has_type(N,object),

    npc(N),
    
    holds(next_to(A,N),T).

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
     

% nop has no direct effects

% =====================================
% Exogenous effects
% =====================================

    
% stove heats items
exo_initiates(hot(I), T) :-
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


% player obtains key from by giving hot pot containing mushroom to elder
exo_initiates(offers(elder,key), T) :-
    talked_to_elder_1,
    talked_to_elder_2,

    holds(has(elder,key),T),
    holds(has(elder,pot),T),
    holds(contains(pot,shroom),T),
    holds(hot(pot),T).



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
:- holds(cold(S),T), holds(warm(S),T), holds(hot(S),T).
:- holds(next_to(A,P1),T), holds(next_to(A,P2),T), P1 != P2.

% =====================================
% Goal
% =====================================

goal_reached :-
    holds(open(door_uuid),h).

:- mode(plan), not goal_reached.

% Subgoals

talked_to_elder_1 :-
    occurs(talk(self,elder),T).


talked_to_elder_2 :-
    occurs(talk(self,elder),T),
    holds(has(elder,pot),T),
    holds(hot(pot),T),
    holds(contains(pot,shroom),T).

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
