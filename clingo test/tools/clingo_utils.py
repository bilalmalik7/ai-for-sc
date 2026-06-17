import clingo

def format_atoms(model: clingo.Model) -> str:
    atoms = sorted(str(atom) for atom in model.symbols(shown=True))
    return " ".join(atoms) if atoms else "<empty>"


def format_cost(cost: list[int]) -> str:
    return ", ".join(str(c) for c in cost) if cost else "none"


def solve(filename: str) -> None:
    ctl = clingo.Control([
        "--models=0",
        "--opt-mode=opt"
    ])

    ctl.load(filename)
    ctl.ground([("base", [])])

    best_cost = None
    best_atoms = None
    model_count = 0

    print(f"Solving: {filename}")
    print()

    with ctl.solve(yield_=True) as handle:
        for model in handle:
            model_count += 1

            atoms = format_atoms(model)
            cost = list(model.cost)

            if cost:
                best_cost = cost
                best_atoms = atoms

            print(f"Model {model_count}: {atoms}")
            print(f"  loss / cost: {format_cost(cost)}")
            print(f"  optimum proven on this model: {model.optimality_proven}")
            print()

        result = handle.get()

    optimum_found = result.satisfiable and result.exhausted and best_cost is not None

    print("Summary")
    print("-------")
    print(f"Models shown: {model_count}")
    print(f"Satisfiable: {result.satisfiable}")
    print(f"Search exhausted: {result.exhausted}")

    if best_cost is not None:
        print(f"Best loss / cost found: {format_cost(best_cost)}")
        print(f"Remaining loss: {format_cost(best_cost)}")
        print(f"Best model: {best_atoms}")
    else:
        print("Best loss / cost found: none")
        print("Remaining loss: none")

    print(f"Optimum found and proven: {optimum_found}")