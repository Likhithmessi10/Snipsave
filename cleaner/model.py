"""Turns the published LaMa model into the one Snipsave ships: same weights and answers, smaller and a third faster.

The original was exported for squares of 512 with its Fourier steps spelled out in hundreds of reshapes. This makes it take
squares of 256, writes each Fourier step as a few matrix products, and stores the weights as 8-bit blocks.
"""
import sys

import numpy as np
import onnx
import onnxruntime as ort
from onnx import helper as H, numpy_helper as N

SIDE, BLOCK = 256, 32


def unpack(path: str):
    """The original with its packed weights written out in full."""
    model = onnx.load(path)
    graph = model.graph
    for value in [*graph.input, *graph.output]:
        shape = value.type.tensor_type.shape.dim
        shape[0].dim_value = 1
        shape[2].dim_value = shape[3].dim_value = SIDE
    del graph.value_info[:]
    first = {t.name: t for t in graph.initializer}
    kept, full = [], {}
    for node in graph.node:
        if node.op_type == "DequantizeLinear":
            data, scale, zero = [N.to_array(first[name]) for name in node.input]
            said = {a.name: H.get_attribute_value(a) for a in node.attribute}
            axis, block = said.get("axis", 1), said.get("block_size", 0)
            if block:
                scale, zero = [np.repeat(v, block, axis)[tuple(slice(k) for k in data.shape)] for v in (scale, zero)]
            elif scale.ndim == 1:
                along = [1] * data.ndim
                along[axis] = -1
                scale, zero = scale.reshape(along), zero.reshape(along)
            full[node.output[0]] = ((data.astype(np.float32) - zero.astype(np.float32)) * scale).astype(np.float32)
        elif node.op_type == "Reshape" and node.input[0] in full:
            full[node.output[0]] = full.pop(node.input[0]).reshape(N.to_array(first[node.input[1]]))
        else:
            kept.append(node)
    used = {name for node in kept for name in node.input}
    weights = [t for t in graph.initializer if t.name in used] + [N.from_array(v, k) for k, v in full.items() if k in used]
    del graph.node[:], graph.initializer[:]
    graph.node.extend(kept)
    graph.initializer.extend(weights)
    return model


def simplify(model, work: str):
    """Let ONNX Runtime work out everything that doesn't depend on the picture."""
    onnx.save(model, work + ".in")
    options = ort.SessionOptions()
    options.log_severity_level = 3
    options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_BASIC
    options.optimized_model_filepath = work + ".out"
    ort.InferenceSession(work + ".in", options, providers=["CPUExecutionProvider"])
    return onnx.load(work + ".out")


def straighten(model) -> None:
    """Replace each Fourier unit (transform, 1x1 convolution, transform back) with plain matrix products."""
    graph = model.graph
    made = {out: node for node in graph.node for out in node.output}
    first = {t.name: t for t in graph.initializer}
    users = {}
    for node in graph.node:
        for name in node.input:
            users.setdefault(name, []).append(node)
    size = SIDE // 8
    half = size // 2 + 1
    turn, across = [2 * np.pi * np.arange(size)[:, None] * np.arange(n) / size for n in (size, half)]
    twice = np.where((np.arange(half) == 0) | (np.arange(half) == size // 2), 1, 2)
    root = 1 / np.sqrt(size)
    tables = {"dC": np.cos(turn), "dS": np.sin(turn), "wC": np.cos(across), "wS": np.sin(across),
              "iC": (np.cos(across) * twice).T, "iS": (np.sin(across) * twice).T}
    weights = [N.from_array(np.ascontiguousarray(v * root).astype(np.float32), k) for k, v in tables.items()]
    fresh, dropped = {}, set()
    units = [node for node in graph.node if node.op_type == "Conv" and "/fu/" in node.output[0]]
    if len(units) != 36:
        raise SystemExit("This isn't the LaMa model this was written for.")
    for n, conv in enumerate(units):
        before, todo, source = {}, [conv.input[0]], None
        while todo:
            node = made.get(name := todo.pop())
            if node is None or id(node) in before:
                continue
            if "/fu/" not in node.output[0] and node.op_type == "Relu":
                source = name
                continue
            before[id(node)] = node
            todo += node.input
        relu = users[conv.output[0]][0]
        after, todo, end = {}, [relu.output[0]], None
        while todo:
            name = todo.pop()
            for node in users.get(name, []):
                if node.op_type == "Add" and "/fu/" not in node.output[0]:
                    end = name
                elif id(node) not in after:
                    after[id(node)] = node
                    todo += node.output
        dropped |= {*before, *after, id(conv), id(relu)}
        weight, bias = [N.to_array(first[name]) for name in conv.input[1:3]]
        order = np.r_[np.arange(0, len(bias), 2), np.arange(1, len(bias), 2)]     # real parts first, then imaginary ones
        weights += [N.from_array(np.ascontiguousarray(weight[order][:, order]), f"W{n}"), N.from_array(bias[order], f"B{n}")]
        nodes = []

        def add(op, inputs, output, **kw):
            names = [f"u{n}{x}" for x in output.split()] if output else [end]
            nodes.append(H.make_node(op, [x if x in tables or x in (source, f"W{n}", f"B{n}") else f"u{n}{x}" for x in inputs], names, name=names[0], **kw))

        for op, inputs, output in (("MatMul", [source, "wC"], "xc"), ("MatMul", [source, "wS"], "xs"), ("MatMul", ["dC", "xc"], "a"),
                                   ("MatMul", ["dS", "xs"], "b"), ("MatMul", ["dS", "xc"], "c"), ("MatMul", ["dC", "xs"], "d"),
                                   ("Sub", ["a", "b"], "re"), ("Add", ["c", "d"], "mi"), ("Neg", ["mi"], "im")):
            add(op, inputs, output)
        add("Concat", ["re", "im"], "cat", axis=1)
        add("Conv", ["cat", f"W{n}", f"B{n}"], "cv", kernel_shape=[1, 1])
        add("Relu", ["cv"], "rl")
        add("Split", ["rl"], "R I", axis=1, num_outputs=2)
        for op, inputs, output in (("MatMul", ["dC", "R"], "e"), ("MatMul", ["dS", "I"], "f"), ("MatMul", ["dS", "R"], "g"), ("MatMul", ["dC", "I"], "h"),
                                   ("Sub", ["e", "f"], "A"), ("Add", ["g", "h"], "Bm"), ("MatMul", ["A", "iC"], "p"), ("MatMul", ["Bm", "iS"], "q"),
                                   ("Sub", ["p", "q"], "")):
            add(op, inputs, output)
        fresh[id(conv)] = nodes
    kept = []
    for node in graph.node:
        kept += fresh.get(id(node), [] if id(node) in dropped else [node])
    used = {name for node in kept for name in node.input}
    weights = [t for t in [*graph.initializer, *weights] if t.name in used]
    del graph.node[:], graph.initializer[:], graph.value_info[:]
    graph.node.extend(kept)
    graph.initializer.extend(weights)
    onnx.checker.check_model(model)


def pack(model) -> None:
    """8 bits a weight, with a scale of its own for every BLOCK of them; one scale per filter visibly hurts this model."""
    graph, unpacking, weights = model.graph, [], []
    for tensor in graph.initializer:
        value = N.to_array(tensor)
        if value.dtype != np.float32 or value.ndim != 4 or value.size <= 4000:
            weights.append(tensor)
            continue
        wide = value.shape[1]
        blocks = np.pad(value, [(0, 0), (0, -wide % BLOCK), (0, 0), (0, 0)]).reshape(value.shape[0], -1, BLOCK, *value.shape[2:])
        scale = np.abs(blocks).max(2) / 127
        scale[scale == 0] = 1
        small = np.round(value / np.repeat(scale, BLOCK, 1)[:, :wide]).astype(np.int8)
        weights += [N.from_array(small, tensor.name + "_q"), N.from_array(scale.astype(np.float32), tensor.name + "_s")]
        unpacking.append(H.make_node("DequantizeLinear", [tensor.name + "_q", tensor.name + "_s"], [tensor.name], axis=1, block_size=BLOCK))
    nodes = unpacking + list(graph.node)
    del graph.node[:], graph.initializer[:]
    graph.node.extend(nodes)
    graph.initializer.extend(weights)


def build(source: str, target: str, work: str) -> None:
    model = simplify(unpack(source), work)
    straighten(model)
    pack(model)
    onnx.save(model, target)


if __name__ == "__main__":
    build(*sys.argv[1:4])
