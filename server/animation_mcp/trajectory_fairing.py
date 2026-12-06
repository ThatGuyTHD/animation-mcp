"""Bounded temporal smoothing with caller-owned per-frame feasibility rules."""
from . import kinematics as K


def _band_solver(matrix, diagonal, loop):
    """Factor a positive definite path/ring matrix once, then solve 3D RHSs.

    Interleaving opposite ends of a ring keeps its second-neighbor edges within
    four columns. Storage and factorization stay linear in the frame count.
    """
    count = len(matrix)
    order = list(range(count))
    if loop:
        order = []
        for i in range((count + 1) // 2):
            order.append(i)
            if count - 1 - i != i:
                order.append(count - 1 - i)
    inverse = {f: i for i, f in enumerate(order)}
    width = max(abs(inverse[f] - inverse[j]) for f, row in enumerate(matrix) for j in row)
    lower = [{} for _ in order]
    for i, f in enumerate(order):
        for j in range(max(0, i - width), i + 1):
            value = matrix[f].get(order[j], 0.) + (diagonal if i == j else 0.)
            value -= sum(lower[i].get(k, 0.) * lower[j].get(k, 0.)
                         for k in range(max(0, i - width, j - width), j))
            lower[i][j] = value ** .5 if i == j else value / lower[j][j]

    def solve(rhs):
        y = []
        for i, f in enumerate(order):
            value = rhs[f]
            for j, coefficient in lower[i].items():
                if j != i:
                    value = K.vsub(value, K.vscale(y[j], coefficient))
            y.append(K.vscale(value, 1 / lower[i][i]))
        x = [None] * count
        for i in range(count - 1, -1, -1):
            value = y[i]
            for j in range(i + 1, min(count, i + width + 1)):
                value = K.vsub(value, K.vscale(x[j], lower[j].get(i, 0.)))
            x[i] = K.vscale(value, 1 / lower[i][i])
        result = [None] * count
        for i, f in enumerate(order):
            result[f] = x[i]
        return result
    return solve


def fair_projected_vectors(reference, seconds, movable, project, fps, loop=False):
    """Regularize added displacement, velocity and acceleration in seconds.

    Alternating a global banded solve with exact caller projections avoids the
    slow propagation of frame-by-frame smoothing at higher frame rates. Only
    consecutive controlled samples share penalties. Fixed boundary samples are
    eliminated from the solve exactly; rejected projections keep the previous fit. The iteration returns
    the projected feasible trajectory, not an unconstrained intermediate. This
    is not a global-optimum guarantee for nonconvex constraints.
    """
    count = len(reference)
    movable = sorted(set(movable))
    if not movable:
        return list(reference)
    matrix = [{f: 1.} for f in range(count)]
    penalties = []
    for f in range(count):
        for offsets, coefficients, power in [((0, 1), (-1, 1), 2), ((-1, 0, 1), (1, -2, 1), 4)]:
            ids = [(f + i) % count if loop else f + i for i in offsets]
            if not all(0 <= i < count and i in seconds for i in ids):
                continue
            weight = (fps * min(seconds[i] for i in ids)) ** power
            if weight <= 0:
                continue
            penalties.append((ids, coefficients, weight))
            for i, a in zip(ids, coefficients):
                for j, b in zip(ids, coefficients):
                    matrix[i][j] = matrix[i].get(j, 0.) + weight * a * b
    # Eliminate fixed samples exactly. Iterating their boundary constraints via
    # dual updates wastes convergence effort and can leave high-rate paths with
    # a sharp first/last step even though those positions are already known.
    inverse = {f: i for i, f in enumerate(movable)}
    reduced = [{inverse[j]: v for j, v in matrix[f].items() if j in inverse} for f in movable]
    rhs_reference = []
    for f in movable:
        value = reference[f]
        for j, coefficient in matrix[f].items():
            if j not in inverse:
                value = K.vsub(value, K.vscale(reference[j], coefficient))
        rhs_reference.append(value)
    penalty = max(1., max(sum(abs(v) for v in row.values()) for row in reduced) ** .5)
    solve = _band_solver(reduced, penalty, loop)
    result = list(reference)
    dual = [(0., 0., 0.)] * count
    def objective(values):
        total = sum(K.vdot(K.vsub(a, b), K.vsub(a, b)) for a, b in zip(values, reference))
        for ids, coefficients, weight in penalties:
            difference = (0., 0., 0.)
            for f, coefficient in zip(ids, coefficients):
                difference = K.vadd(difference, K.vscale(values[f], coefficient))
            total += weight * K.vdot(difference, difference)
        return total
    best = list(reference)
    best_cost = objective(best)
    for iteration in range(256):
        unconstrained = list(reference)
        values = solve([K.vadd(rhs_reference[i], K.vscale(K.vsub(result[f], dual[f]), penalty))
                        for i, f in enumerate(movable)])
        for f, value in zip(movable, values):
            unconstrained[f] = value
        previous = list(result)
        for f in movable:
            value = project(f, K.vadd(unconstrained[f], dual[f]))
            if value is not None:
                result[f] = value
        cost = objective(result)
        if cost < best_cost:
            best, best_cost = list(result), cost
        dual = [K.vadd(dual[f], K.vsub(unconstrained[f], result[f])) for f in range(count)]
        residual = max(K.vdist(unconstrained[f], result[f]) for f in range(count))
        movement = max(K.vdist(result[f], previous[f]) for f in range(count))
        if residual < 1e-8 and movement < 1e-8:
            break
        # A fixed penalty is slow on low-frequency free motion and on fixed
        # boundaries. Balance constraint and temporal residuals without changing
        # the objective, keeping the unscaled multiplier invariant.
        if iteration % 8 == 7:
            new_penalty = penalty
            if residual > 10 * penalty * movement:
                new_penalty = min(1e6, penalty * 2)
            elif penalty * movement > 10 * residual:
                new_penalty = max(1., penalty / 2)
            if new_penalty != penalty:
                dual = [K.vscale(v, penalty / new_penalty) for v in dual]
                penalty = new_penalty
                solve = _band_solver(reduced, penalty, loop)
    # Nonconvex projections can oscillate. Keep the best feasible fit, including
    # the input, rather than returning a degraded final solver iterate.
    return best
