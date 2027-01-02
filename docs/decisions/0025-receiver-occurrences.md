# 0025. Distinguish receiver uses from references to a class name

- Status: Accepted
- Date: 2026-12-29
- Discussion: [#737](https://github.com/SaltedTan/virgil-language-server/pull/737)

## Context

Virgil permits a class or variant named `this`. In the following program,
the receiver and the class name have the same spelling and definition.

```virgil
class this { var x: int; def f() { var y = this.x; } }
```

Renaming both tokens to `Foo` still verifies. Both uses still resolve to the
same declarations, but `y` changes from `int` to `Foo -> int`.

## Decision

Preserve the verifier's distinction between a receiver and a type name.
Only a local binding that resolves to the enclosing class represents the
receiver. The collector follows captures before making that distinction.

In version 21 of the [worker protocol](0004-analysis-worker-process.md#channel-and-framing),
the worker complements the length of a receiver occurrence. Like the
complemented declaration index for writes, it takes the same number of
signed LEB128 bytes. The decoder accepts the flag only on a four-byte read
that targets a class or variant. It stores the flag in the length's sign bit
in both coordinate layouts.

## Consequences

Definition still leads to the class. References, highlights, and rename
exclude the receiver. The rename preflight checks that each occurrence
keeps its receiver flag. The result and snapshot need no extra space.
Server and worker must be upgraded together.

## Alternatives considered

Refusing every rename of a class named `this` would also block safe edits.
Skipping every use spelled `this` would miss genuine uses such as `p: this`.
