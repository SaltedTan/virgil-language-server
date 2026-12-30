# Your first Virgil project

See a type error disappear as you edit, then use hover and go-to-definition across two files. All you need is [an editor set up for Virgil](../README.md#quick-start). This example uses no external libraries.

## Create the example

Paste this block into a Linux, macOS or WSL terminal. It creates a new `first-project` folder in the current directory and stops if that name already exists. If you prefer, copy the [three example files](examples/first-project/) by hand, including the hidden `.virgil-lsp.json`.

```sh
mkdir first-project && (
  set -e
  cd first-project

  cat > .virgil-lsp.json <<'JSON'
{
  "version": 1,
  "projects": [
    {
      "name": "first-project",
      "sources": ["Greeter.v3", "Main.v3"]
    }
  ]
}
JSON

  cat > Greeter.v3 <<'VIRGIL'
// Copyright 2026 The Virgil Language Server Authors.
// SPDX-License-Identifier: Apache-2.0
component Greeter {
	def message() -> string { return "hello, world"; }
}
VIRGIL

  cat > Main.v3 <<'VIRGIL'
// Copyright 2026 The Virgil Language Server Authors.
// SPDX-License-Identifier: Apache-2.0
component Main {
	def run() {
		var greeting: int = Greeter.message();
	}
}
VIRGIL
)
```

The project file tells the server to analyze `Greeter.v3` and `Main.v3` together. You only need to open `Main.v3`.

## Open the folder and the file

- **VS Code** — Choose **File → Open Folder…**, select `first-project`, then open `Main.v3`. The extension runs only in [trusted workspaces](https://code.visualstudio.com/docs/editor/workspace-trust).
- **Neovim or LazyVim** — From the terminal where you created the folder, run `cd first-project && nvim Main.v3`.

## Fix the type error

After the first analysis, you should see one error on `Greeter.message()`.

> `expected int in var initialization, got Array<byte>`

`Greeter.message()` returns a string. Virgil calls that type `Array<byte>` in diagnostics. In `Main.v3`, change the type of `greeting` from `int` to `string`.

```virgil
var greeting: string = Greeter.message();
```

The error should disappear even before you save.

## Check hover and go-to-definition

Put the cursor on **`message`** in `Greeter.message()`.

| Editor | Show the signature | Jump to the definition |
| --- | --- | --- |
| VS Code | Hover with the mouse | `F12` |
| LazyVim | `K` | `gd` |
| Plain Neovim | `K` | `:lua vim.lsp.buf.definition()` |

Hover should show `def message() -> Array<byte>`. Go-to-definition should open `Greeter.v3` at this declaration.

```virgil
def message() -> string { return "hello, world"; }
```

## If something is missing

- **No error or hover?** Check that all three files are saved in the same folder. Open `.virgil-lsp.json` and fix any errors shown there. [Check that the server started](troubleshooting.md#the-server-doesnt-start).
- **Syntax errors appear, but hover is empty?** Check the [project selection](troubleshooting.md#the-file-is-in-no-project). A file outside the project still gets syntax checks.

## Use your own code

[Adapt the project file](configuration.md#start-with-one-program) to match the files you compile together. If you use Virgil libraries such as `lib/util`, see [how to select libraries](configuration.md#the-virgil-root).
