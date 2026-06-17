# Tutorial Plan Extract

Source LP: `clingo test/asp/tutorial_solution.lp`

| t | symbolic action | DiscoveryWorld action |
|---:|---|---|
| 0 | `move(self,fridge)` | `{"action": "TELEPORT_TO_OBJECT", "arg1": 20560}` perform action, then tick |
| 1 | `open(self,fridge)` | `{"action": "OPEN", "arg1": 20560}` perform action, then tick |
| 2 | `take(self,pot,fridge)` | `{"action": "PICKUP", "arg1": 55148}` perform action, then tick |
| 3 | `move(self,stove)` | `{"action": "TELEPORT_TO_OBJECT", "arg1": 21044}` perform action, then tick |
| 4 | `open(self,stove)` | `{"action": "OPEN", "arg1": 21044}` perform action, then tick |
| 5 | `activate(self,stove)` | `{"action": "ACTIVATE", "arg1": 21044}` perform action, then tick |
| 6 | `put(self,pot,stove)` | `{"action": "PUT", "arg1": 55148, "arg2": 21044}` perform action, then tick |
| 7 | `nop` | `null` tick environment only; no API action |
| 8 | `nop` | `null` tick environment only; no API action |
| 9 | `nop` | `null` tick environment only; no API action |
| 10 | `take(self,pot,stove)` | `{"action": "PICKUP", "arg1": 55148}` perform action, then tick |
| 11 | `move(self,elder)` | `{"action": "TELEPORT_TO_OBJECT", "arg1": 28438}` perform action, then tick |
| 12 | `give(self,pot,elder)` | `{"action": "PUT", "arg1": 55148, "arg2": 28438}` perform action, then tick |
| 13 | `talk(self,elder)` | `{"action": "TALK", "arg1": 28438}` perform action, then tick |
| 14 | `take(self,key,elder)` | `{"action": "PICKUP", "arg1": 12689}` perform action, then tick |
| 15 | `move(self,door_uuid)` | `{"action": "TELEPORT_TO_OBJECT", "arg1": 44287}` perform action, then tick |
| 16 | `open(self,door_uuid)` | `{"action": "OPEN", "arg1": 44287}` perform action, then tick |
| 17 | `nop` | `null` tick environment only; no API action |
