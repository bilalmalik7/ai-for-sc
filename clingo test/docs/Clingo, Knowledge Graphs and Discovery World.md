# Clingo, Knowledge Graphs, and DiscoveryWorld

This is a conceptual design note for a Clingo-friendly knowledge graph schema.
It is useful background for the KG export tools in `clingo test/tools/`, but it
is not the best first read for the current sandbox.

Start here instead:

- `../README.md`
- `DISCOVERYWORLD_SYMBOLIC_PIPELINE.md`

Those files describe the current working path from a dialogue-aware Tutorial ASP
model to an ordered plan and live DiscoveryWorld execution.

### What is Clingo?
- Answer Set Programming (Find a model satisfying the given specifications)

### Why Integrate Knowledge Graphs with Clingo?
- Enforcing guardrails and Consistency
- Planning and optimization
- Deriving theorems
- Exploring hypotheticals
- Modelling Dynamics
- Modelling Causality
## Integrating Knowledge Graphs with Clingo
### Entities and Types
In a KG relevant entities can simply be added as nodes. `(name:type)` is cypher notation for the node with name/label `name` of type `type`, which we’ll use throughout. In Clingo, the straightforward way to do the same kind of definition, is done by using `type` as a predicate applying to `name`, like so: `type(name).` However, if we want to explicitly distinguish between types and predicates, which may be cleaner, we can include a further predicate `has_type(name,type)`. Alternatively, if we use the direct types-as-predicates-approach, we ought to make sure that the type declarations are in a clearly delineated section (perhaps at the very beginning of a file). But I am convinced the `has_type` approach is much more robust.
In the KG translation, `has_type(Entity,Type)` is represented by giving the node named by `Entity` the corresponding Neo4j label, e.g. `has_type(self,agent)` becomes `(self:agent {name: "self"})`. Role predicates such as `npc(elder)` remain predicate/category facts rather than type labels.
For the tutorial, the list of relevant nodes corresponding to material entities in DW is:

| KG Cypher         | Clingo (direct)   | Clingo (explicit)          | Description                                                                                      |
| ----------------- | ----------------- | -------------------------- | ------------------------------------------------------------------------------------------------ |
| `(self:agent)`    | `agent(self).`    | `has_type(self,agent).`    | The player.                                                                                      |
| `(elder:object)`  | `npc(elder).`     | `has_type(elder,object).`  | The elder, who has the key to the door; `npc` is a role predicate.                               |
| `(door:object)`   | `object(door).`   | `has_type(door,object).`   | The door through which the player must leave.                                                    |
| `(pot:object)`    | `object(pot).`    | `has_type(pot,object).`    | The pot containing the shroom. Must be heated on the stove and given to elder to obtain the key. |
| `(key:object)`    | `object(key).`    | `has_type(key,object).`    | The key.                                                                                         |
| `(shroom:object)` | `object(shroom).` | `has_type(shroom,object).` | The shroom inside the pot.                                                                       |
| `(stove:object)`  | `object(stove).`  | `has_type(stove,object).`  | The stove used for heating the pot.                                                              |
| `(fridge:object)` | `object(fridge).` | `has_type(fridge,object).` | The fridge containing the pot.                                                                   |
(Here we have chosen an ontology so far consisting of two core material/entity types: `agent` and `object`. `npc` is treated as a predicate/role rather than a type.)
After deciding on either approach, the translation between KGs and Clingo should be easily manageable. 

We can enforce that each entity has at most one type, via constraints. (See section Constraints/Guardrails.)
### Predicates 
Entities usually don’t just merely have a type, but also have predicates/properties apply to them. Consider, for instance, that the stove is an appliance. This means that the predicate `appliance` applies to the entity `stove` of type `object`. Both can be represented straightforwardly in both KGs and Clingo. For the latter, we simply do what we did above: e.g. `appliance(stove).` Of course, in the explicit version, we’ll have to include `has_type(appliance,predicate)` in the entity declaration section. 
For KGs, we employ the cypher syntax `(node1:type1)-[edge_name:label]->(node2:type2)` to express that there is a directed edge with name `edge_name` of type `label`, from `node1` of `type1` to `node2` of `type2`. The above predicate expression can then be written as `(appliance:predicate)-[:applies_to]->(stove:object).`[^1] 
The above entities have the following predicates true of them at all times:

| KG Cypher                                              | Clingo               |
| ------------------------------------------------------ | -------------------- |
| `(appliance:predicate)-[:applies_to]->(stove:object)`  | `appliance(stove).`  |
| `(door:predicate)-[:applies_to]->(door:object)`        | `door(door).`        |
| `(container:predicate)-[:applies_to]->(stove:object)`  | `container(stove).`  |
| `(container:predicate)-[:applies_to]->(pot:object)`    | `container(pot).`    |
| `(container:predicate)-[:applies_to]->(fridge:object)` | `container(fridge).` |
| `(place:predicate)-[:applies_to]->(stove:object)`      | `place(stove).`      |
| `(place:predicate)-[:applies_to]->(door:object)`       | `place(door).`       |
| `(place:predicate)-[:applies_to]->(fridge:object)`     | `place(fridge).`     |
| `(place:predicate)-[:applies_to]->(elder:object)`      | `place(elder).`      |
| `(item:predicate)-[:applies_to]->(pot:object)`         | `item(pot).`         |
| `(item:predicate)-[:applies_to]->(key:object)`         | `item(key).`         |
| `(item:predicate)-[:applies_to]->(shroom:object)`      | `item(shroom).`      |
Note, that we omit the name of the `applies_to`-edge, since we won’t need it in a one-place-predicate expression. Moreover, although we have two nodes named `door`, they are distinguished by their type. E.g. `door:predicate` vs. `door:object`.
Again, translating back and forth here should not be difficult.
### Relations
Usually, entities don’t just have only predicates apply to them, but they also *relate* to one another in different ways. Relations (ultimately just a generalization of predicates) come in an infinite variety of flavors, distinguished by their *arity*, which is the number of objects they relate. The most common kind of relations are *binary* relations (e.g. relations of arity 2), meaning they relate *exactly two* objects to one another. A ternary relation of arity 3 would relate three objects, and so on. 
For the DW tutorial at least, the relations between objects are dynamic, and beyond spatial relations like “the fridge is *left of* the stove”, their truth thereby changes with time. Spatial relations, however, are of little interest to an agent that possesses the ability to teleport to any place, which we currently suppose. 

Let us therefore consider, as an example of a relevant binary relation, the relation of *containment*. We’ll ignore the dynamics for now, and treat those in the next section. As an example, consider the proposition, that the pot contains the shroom. In Clingo, this amounts to simply writing: `contains(pot,shroom).` A ternary expression, for instance, “The player puts the pot into the stove”, is easily expressed as `puts(self,pot,stove).` Likewise for higher-order relations.
Doing this in a KG, leaves us with two options for the binary case, one of which is more intuitive, but less appropriate for our schema, because it does not generalize. The simple option is to just write `(pot:object)-[:contains]->(shroom:object)`. This gets the job done, for any binary relation, but fails to generalize to higher order predicates. Edges are, by default (and in particular in Neo4j), binary only. That means we can easily relate two objects via a binary edge, but not so three objects, because we do not have ternary edges.[^2]

For this reason, I propose the following schema: we implement a binary (or higher-order) relation by employing a relation-*node*, with different types of edges, corresponding to the *positions of application*. What do I mean by this? The relation `contains` has arity 2, and therefore applies to exactly two objects. The position of the application matters: `contains(pot,shroom)` is not the same as `contains(shroom,pot)`. In the former expression, `pot` occupies position 1, while `shroom` occupies position 2. Conversely, in the latter expression, the positions are reversed. To faithfully capture this crucial difference, we therefore employ different kinds of edges, like so:
```
(contains:relation_type)-[:applies_to_1]->(pot:object),
(contains:relation_type)-[:applies_to_2]->(shroom:object).
```
The number after `applies_to` signifies the position of the application: `pot` occupies the 1st position, while `shroom` occupies the 2nd. 
The schema easily generalizes to any arity:
```
(relation_name:relation_type_n)-[:applies_to_1]->(entity:type),
(relation_name:relation_type_n)-[:applies_to_2]->(entity:type),
...
(relation_name:relation_type_n)-[:applies_to_n]->(entity:type).
```
### (Complex) Logical Propositions
There are, however, more complex expressions than n-ary predicates applying to objects. In fact, we have not talked about connectives, quantifiers or consistency at all, up until this point. This is necessary, though, if we want to successfully express all relevant information in the KG. Since Clingo is a logic-programming language, it natively supports the kinds of logical concepts expressed above. We will focus therefore on the KG side of things, and mention the Clingo equivalents at the end.
#### Pointers
Even the simplest kinds of expressions we’ve looked at so far, namely a predicate `P` applying to a an object `X`, consist of multiple nodes. If we want to relate the entire proposition `P(X)` to another proposition `Q`, we’ll need a way to talk about `P(X)`, as a whole. 
In come *pointers*!
A pointer node `(p:prop)` has pointer-edges to all nodes involved in a proposition. So if we want to create a pointer at the proposition that the stove is an appliance, we could do so like this:
```
(appliance_applies_to_stove:prop)-[:points_at]->(appliance:predicate).
(appliance_applies_to_stove:prop)-[:points_at]->(stove:object).
```
This allows us to talk about the expression `appliance(stove)` as a single unit, which can be employed in other constructions. This is because the following cypher query:
```
MATCH (p:prop {name : "appliance_applies_to_stove"})
			
MATCH (p)-[]->(n)
MATCH (p)-[]->(m)

MATCH (n)-[r]->(m)

RETURN n,m,r
```
matches all nodes pointed at by `(appliance_applies_to_stove:prop)`, as well as any edges between them. This allows the exact reconstruction of the whole subgraph, and thus the pointer is a valid placeholder for it.
We don’t need anything like this in clingo, because propositions can be talked about and related amongst one another natively.
#### Connectives
With pointers in place, connectives can easily be introduced. However, while it is tempting, one shouldn’t express connectives directly as edges, because then nested statements become impossible. 
Instead, each connective gets its own node, and has particular edges corresponding to the connective-type.
One can decide whether one would like to have different types for different connectives, or subsume them all under `prop`. I’ll go with the latter approach. The distinction between connectives is then realized by the *edge*-type, rather than the node type. 
So, if we want to say “the stove is an appliance AND the stove is on”, we get:
```
(app_and_on:prop)-[:and]->(appliance_applies_to_stove:prop).
(app_and_on:prop)-[:and]->(on_applies_to_stove:prop).
```
Likewise for the other binary connectives. The implication, however, is an exception, because it isn’t commutative. Therefore we have to different kinds of edges. Let’s use “IF the fridge contains a mushroom, THEN the fridge is a container”:
```
(contains_imp_container:prop)-[:if]->(fridge_contains_mushroom:prop).
(contains_imp_container:prop)-[:then]->(container_applies_to_fridge:prop).
```
the negation is a unary connective. So we only need a single edge of type `neg`:
```
(neg_stove_applies_to_self:prop)-[:neg]->(stove_applies_to_self:prop).
```
to express that self is not a stove.
We could also think about naming schemes. 
#### Quantifiers and Variables
##### In Clingo
A predicate of the form `P(X):- Q(X)` is actually a universally quantified implication over the variable `X`: $$\forall X:Q(X)\to P(X).$$But this isn’t all we can do. If we look at `P(X):- Q(X,Y)`, we can see that the variable `Y` does not appear in the header. This means that `Y` will be automatically existentially quantified, so that the above expression is logically expressed as: $$\forall X: (\exists Y:Q(X,Y))\to P(X).$$We easily obtain $n$-place predicates as well: 
```
P(X_1,...,X_n) :- 
	Q_1(X_1,...,X_n),
	...,
	Q_n(X_1,...,X_n).
```
Expressed in FOL we read the above declaration as:
$$\forall X_{1},\dots,X _{n}:Q_{1}(X_{1},\dots,X_{n})\land \dots \land Q_{n}(X_{1},\dots,X_{n}).$$
In all honesty, there isn’t that much more that we need.
Of course, Clingo supports automated reasoning over all expressions of this kind and more.
##### In Knowledge Graphs
Here, we have to be a little more clever. How do we express a universal like $\forall X:Q(X)\to P(X)$, for instance, `self_near(Place) :- self_at(Place)`, in a KG?  There are 3 crucial parts to this statement:
1. The quantifier
2. The variable
3. The proposition/term involving the variable
Each of these will be represented by a dedicated node, and then related via appropriate edges. 
The quantifier will simply be a node of type `prop`, acting as a pointer for the entire universal proposition. From it, two types of edges emanate: `udomain` and `uscope`. The `udomain`-edge points to different nodes of the respective types, which will then function as the variables. The `uscope`-edge points to a `prop` involving the `domain` nodes.
The same can be done for existential quantifiers using `edomain` and `escope`. 
#### Constraints
A crucial feature of clingo is the ability to express constraints. If we write 
```
:- holds(on(Ap),T), holds(off(Ap),T).
```
this means that it cannot be the case that an appliance `Ap` is both on and off at the same time `T`. Any model not satisfying this constraint is therefore rejected by Clingo’s search procedure.

Expressing this constraint in a KG could be done in a number of ways, but the simplest is to add a constraint node `(c:dynamic_constraint)`, which has edges to the pointers for all of the propositions, that cannot cooccur at the same time. Think of it as a big NAND over all timesteps. 
#### Guardrails
There are also more general schematic/structural constraints. For instance, as mentioned in the beginning, each node only gets a single type. So what we can do is to enforce this via a constraint:
```
:- has_type(Entity,Type_1), has_type(Entity,Type_2), Type_1 != Type_2.
```
Since this is a *structural* constraint, we cannot, or rather *do not* *have* to represent it inside the KG, because it is a fact about the KG itself!

There are, however, also important *schematic constraints* relating to the exact construction of the KG, s.t. it can be translated into clingo properly. Especially concerning the `prop` type.
If we have a `prop` node, it can only have one of the following kinds of edges, or combination of edges:
1. `points_at`
2. `and`
3. `or`
4. `iff`
Of the above, it can have any number. Of the combinations below it must have particular numbers: 
5. `if` + `then` (exactly those two per node) 
6. `udomain` (any number) + `uscope` (exactly 1)
7. `edomain` (any number) + `escope` (exactly 1)
But the + signifies, that it always needs both edge types to be present, in order to be valid. What’s, for instance, an implication without an `if` part? Or a universal with no `domain`?

These schematic constraints, are, conversely, already encoded in the clingo syntax. So we do not need to worry about encoding them there. But where else? 
We could still use clingo, in principle. But we can also just write a standalone script for that. I guess we’ll have to see. 
Maybe the most elegant thing would be to encode these facts into the KG itself, and then have them be translated into clingo constraints, and then those are used to check whether the KG is in fact soundly constructed. 
### Dynamics and Causality
Discovery world is *dynamic* — that is, things there are subject to change over time. Moreover, discovery world is *discrete*, meaning time is not continuous, but rather divided into concrete individual steps. To reason, plan and operate logically in discovery world, therefore, our KG and logical calculus needs to support dynamics.
##### States and Timepoints
Within formal logic, there are several approaches to time — the simplest of which should already be sufficient for our purposes. Essentially, we attach to each *point in time* a *state* — e.g. a collection of propositions true at that time.
Formally, each state can simply be indexed by a natural number $t$, as $\mathbb{N}$ forms a *discrete, linear order*. 
Thus, we can characterize a discovery world run or *trajectory* as a function $T:\mathbb{N}\to \mathcal{S}$, where $\mathcal{S}$ is the set of all possible states. If $P \in T(t)$, we say that $P$ is true at time $t$. If it is possible for $P$ to be true at one time, but false at another, we call $P$ a *fluent*.

The way to represent states and timepoints in our knowledge graph is relatively straightforward. For each timepoint $t$ we create a node `(t:timepoint).` From it edges emanate to each fluent $F$ true at time $t$, like so: 
	`(t:timepoint)-[:holds]->(fluent_1:proposition),
	`...`
	`(t:timepoint)-[:holds]->(fluent_n:proposition).
Correspondingly, we can do the same thing in Clingo, via a simple predicate `holds(F,T)`.  
The table below shows how to formalize the initial state of DW in both the KG and Clingo:

ADD TABLE!

The translation should, again, be easy.

TIME HORIZON
##### Causality and Actions
In DW, we don’t just have different things true at different times, but also *causal connections* between occurrences. One event may influence another. Perhaps, the most important of these causal connections are those that involve the *player’s actions*. 
Roughly speaking, in each state there is a set of actions available to the player. If one of these available actions is chosen, this will have an effect on the next state. If, for instance, the player activates the stove at time $t$, then, at time $t+1$, the stove will be on (and no longer be off). Crucially, had the player not performed the action of opening the fridge, then the fridge would’ve remained closed.
Since this is a form of logical inference from one state to the next, this is the first time where Clingo and the KG depart in functionality. Clingo can handle this in a couple of lines of code. A KG, on the other hand, cannot, by itself, handle inference, at all.

##### Representing Actions in Clingo: Action Conditions
So how does Clingo represent an action’s performance and effects?
First we should define the conditions that have to be met for an action to be performed successfully. This can be done quite easily by a predicate `can_do(Action,Timepoint).` For instance, the conditions for activating an appliance can be expressed as:
```
can_do(activate(A,Ap),T) :-
	step(T),
	agent(A),
	appliance(Ap),
	
	holds(at(A,Ap),T),
	holds(off(Ap),T).
```
So, in words: an agent `A` can activate an appliance `Ap` at a valid timestep `T`, if `A` is located at `Ap` and `Ap` is off, at time `T`. Similar conditions can and must be defined for all other actions.
Like in DW, we assume that it is indeed possible to perform an action, whose conditions aren’t met — the result of that action will then simply be nothing. 
For representing the fact that the action of activating the stove did indeed occur at some time, one might simply consider writing: `holds(activate(self,stove),T).` However, we will distinguish between mere facts of the world and action-decisions performed by the player, by using a dedicated `occurs(Action,Time)` predicate. This will also play an important role in planning and optimization, later on.
##### Representing Actions in Clingo: Action Effects
If, however, an action is performed, whose conditions *are* met, we will have an effect. Take again the example of activating the stove. How do we represent, or rather *infer* the fact, that if the player activates the stove at time $t$, given that the conditions are met, it will be on at time $t+1$, and no longer be off? 
First, it is important to see, that there are two things happening at the same time. One state is being *initiated* by the action e.g. the stove being on, while another is being *terminated* by it e.g. the stove being off. 
Every action is like this: initiating one state, while terminating another. 
Representing this fact in clingo amounts to defining two simple predicates for each action:
```
initiates(activate(A,Ap), on(Ap), T) :-
    occurs(activate(A,Ap),T),
    can_do(activate(A,Ap),T).

terminates(activate(A,Ap), off(Ap), T) :-
    occurs(activate(A,Ap),T),
    can_do(activate(A,Ap),T).
```
With this, we can finally wrap it up, by employing the `holds` predicate once more:
```
holds(F,T+1) :-
	step(T),
	initiates(_,F,T).
```
So a fluent `F` holds at time `T+1`, if it was initiated by whatever action, at a valid timepoint `T`. 
This captures the “positive” causal effect of performing an action.

To see where *termination* fits in, we will have to discuss *inertia*.
##### Inertia
A crucial feature of dynamics, is that while certain things change over time, most things, by default, retain their truthvalue from one timepoint to the next. This fact is called *inertia*. 
Since we express time-contingent truth via the `holds` predicate, we can define its truth or falsity for future timesteps, as well, like so:
```
holds(F,T+1) :-
	holds(F,T),
	not terminates(_,F,T).
```
In words: a fluent $F$ holds at time $t+1$, if it already holds at time $t$, and was not terminated at time $t$. 
E.g. if something’s true, it will remain true, unless it is terminated by an action.

`nop` is the special action that doesn’t do anything, except increment the timer. In clingo we simply declare it as an action, but don’t specify it any further. not describing any effects is the same as declaring that there are no effects.
##### Exogenous Effects
But the story is not quite complete. It is not just the player’s actions that exert causal influence, but there are also autonomous processes influencing the world state, without depending on the player. We call such effects *exogenous*.
Consider, as an example, an activated stove, which contains a pot. Then, without any input from the player, the stove will heat the pot over time. This can be represented via exogenous initiation and termination predicates, like so:
```
exo_initiates(warm(I), T) :-
    item(I),
    holds(cold(I),T),
    holds(contains(stove,I),T),
    holds(on(stove),T).

exo_terminates(cold(I), T) :-
    item(I),
    holds(cold(I),T),
    holds(contains(stove,I),T),
    holds(on(stove),T).
```
Notice, that these exogenous mechanisms do not depend on any actions, but operate only over fluents and timesteps. These two predicates amount to saying that if a cold item `I` is contained by an active stove at time `T`, it will become warm in the next timestep, and will no longer be cold. 
So, to tie everything together, the actual `holds(F,T+1)` predicate is defined as follows:
```
holds(F,T+1) :-
    step(T),
    initiates(_,F,T).

holds(F,T+1) :-
    step(T),
    exo_initiates(F,T).

holds(F,T+1) :-
    step(T),
    holds(F,T),
    not terminates(_,F,T),
    not exo_terminates(F,T).
```
Something becomes true if it is initiated by either an action, or an exogenous process.
Something remains true, unless it is terminated by either an action, or an exogenous process.
#### Representing Causality in Knowledge Graphs
Now for the question of how to represent all of this complex causal information inside our KG. Again, the knowledge graph will not be able to infer facts from others, but it can store all the facts Clingo needs to infer everything we need. The kind of information we have to store is essentially the action conditions, as well as the causal mechanisms, split into initiation and termination. 
##### Representing Actions 
Let’s begin by representing an action completely. I propose a schema, where each action `A` gets an individual node `(A:action)`. We will need $3$ types of edges, to specify `A`: 
1. `:condition`
2. `:initiates`
3. `:terminates` 
Each of the above edge-types is essentially used to point at a set of propositions: 1. those required to perform `A` successfully, those that become true, after `A` was performed successfully, and 3. those that become false. A full specification of `activate` would look like this:
```
(activate:action)-[1:condition]->(self_at_app:prop),
(activate:action)-[2:condition]->(app_off:prop).

(activate:action)-[1:initiates]->(app_on:prop).

(A:action)-[1:terminates]->(app_off:prop).
```
Where `self_at_app` and `app_off` are like in the section on propositions.
##### Representing Exogenous Mechanisms
An exogenous mechanism can essentially be described in exactly the same way, since we again need to specify the conditions (e.g. “stove is on and contains item”) and whatever is being initiated/terminated (e.g. “item is now warm”/“item is no longer cold”). To differentiate the two, I would only change the type of the node representing an exogenous mechanism. E.g. `(M:mechanism)` or `(M:exo_mech)` instead of `(M:action)`. 
### Optimization and Planning
One of the most powerful features of Clingo is optimization and, relatedly, planning. In fact, “spack”, which is a software used to operate computing-clusters (including the one in Osnabrück), employs Clingo internally to resolve dependency conflicts and version issues, when installing packages.
We can use optimization and planning for finding the optimal way of attaining a goal. For instance, opening a locked door, like in the tutorial. Let us see how.
#### Goals
In clingo, we can easily define a goal state, via a predicate 
```
goal_reached :-
    holds(open(door),h).
```
which becomes true if it holds that the door is open at/by `h` — our chosen time horizon.
Likewise, in a KG, we simply create a goal node `G`, pointing at a proposition `P` representing a goal:
`(G:goal)-[]->(P:prop).`
#### Planning
Clingo has a built-in planning system. Recall, that Clingo is an ASP solver, meaning that given certain facts and constraints, it searches for stable models, that satisfy the specifications. One such constrain can very well be, that the model has to achieve the goal. We would add this constraint simply as
`:- not goal_reached.` Thus any model is excluded from the search, if it does not fulfill the goal.

But, the fulfillment of the goal depends on the actions taken. Since we don’t want to specify the actions ourselves, but rather want clingo to choose them for us, we use the following syntax.
```
1 { occurs(X,T) : action(X) } 1 :-
    step(T).
```
Essentially this tells clingo to choose exactly $1$ action at every valid timestep `T`. 
And again, given the previous constraint, clingo will choose actions in such a way, as to achieve the goal.
#### Optimization
But clingo won’t necessary look for the quickest way to achieve the goal. Just any way will do. This is where optimization comes in, and we tell clingo, what things to keep in mind, when devising a plan.

We do so by describing a cost for each action and failed action, s.t. clingo will prefer doing nothing (nop), when there is nothing to be done, and will avoid performing actions whose conditions aren’t met:
```
cost(T) :-
    occurs(X,T),
    X != nop.

bad(T) :-
    occurs(X,T),
    not can_do(X,T).
```
These predicates are used for counting each occurrence of 1. a non-nop action and 2. a failed action.

With this, we are ready for the magic. Clingo has a built-in optimizer, with which we can prioritize each cost:
```
#minimize { 10@3,T : bad(T) }.

#minimize { 1@2,T : cost(T) }.

#minimize { (h-T)@1,T : occurs(nop,T) }.
```
The notation might look a little opaque, but the `@3` denotes the priority, with a higher number meaning higher priority, so clingo will try to optimize that goal first. Thus, in our case, avoiding failed actions gets the highest priority, and therewith also the highest cost (e.g. `10` vs `1`). 
The second goal tells us to do with as little non-nop actions as possible, while the third tells us to prefer nop’s later. 

Clingo will then iteratively look for the optimum in the search space, and will state so, if it has found it. 
In our case, finding the optimum amounts to an action sequence that avoids any failed actions, performs as few valid actions as possible, as early as possible, and does nothing for the rest of the time horizon.
### Output
The output will look something like this:
```
Answer: 1
...
Answer: 2
...
Answer: 3
occurs(move(self,fridge),0) 
occurs(open(self,fridge),1) 
occurs(take(self,pot,fridge),2) 
occurs(move(self,stove),3) 
occurs(open(self,stove),4) 
occurs(put(self,pot,stove),5)
occurs(activate(self,stove),6) 
occurs(nop,7) 
occurs(nop,8) 
occurs(take(self,pot,stove),9) 
occurs(move(self,elder),10) 
occurs(nop,11) 
occurs(give(self,pot,elder),12) 
occurs(move(self,door),13)
occurs(open(self,door),14)      
goal_reached

Optimization: 12
OPTIMUM FOUND

Models       : 3
  Optimum    : yes
Optimization : 12
Calls        : 1
Time         : 0.104s (Solving: 0.03s 1st Model: 0.00s Unsat: 0.02s)
CPU Time     : 0.000s
```


### QUESTIONS
- problems with door:predicate vs. door:object. Easiest fix: is_door:predicate vs door:object. Or include each objects UUID in the object names. E.g. `door_1234:object`. 


[^1]: We could also do the inverse ``(stove:object)-[:is]->(appliance:predicate)``, but I believe that keeping objects as leaves makes the most sense layout-wise. 

[^2]: Graphs that do have ternary or even higher-order edges are called hypergraphs. They are not natively supported in Neo4j, but can, in principle, be implemented using the available node-labelled graphs. For our purposes, however, I believe that implementing our schema in such a way does more harm than good.
