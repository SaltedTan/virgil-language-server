# Your first Virgil project

See a type error disappear as you edit, then use hover and go-to-definition across two files. All you need is [an editor set up for Virgil](../README.md#quick-start). This example uses no external libraries.

## 1. Create the example

Paste this block into a Linux, macOS, or WSL terminal. It creates a new `first-project` folder in the current directory and stops if that folder already exists. (You can also copy the [checked-in example files](examples/first-project/) by hand, including `.virgil-lsp.json`.)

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
component Greeter {
	def message() -> string { return "hello, world"; }
}
VIRGIL

  cat > Main.v3 <<'VIRGIL'
component Main {
	def run() {
		var greeting: int = Greeter.message();
	}
}
VIRGIL
)
```

`.virgil-lsp.json` tells the server to analyze `Greeter.v3` and `Main.v3` together. You only need to open `Main.v3`.

## 2. Open the folder and `Main.v3`

- **VS Code:** choose **File → Open Folder…**, open `first-project` in a [trusted workspace](https://code.visualstudio.com/docs/editor/workspace-trust), then open `Main.v3`.
- **Neovim or LazyVim:** run `cd first-project && nvim Main.v3`.

## 3. Fix the type error

You should see one type error on `Greeter.message()`:

> `expected int in var initialization, got Array<byte>`

(`Array<byte>` is how Virgil spells `string` in compiler diagnostics.) In `Main.v3`, change `int` to `string`:

```virgil
var greeting: string = Greeter.message();
```

The error disappears as you type, even before saving.

## 4. Try hover and go-to-definition

Put the cursor on **`message`** in `Greeter.message()`:

| Editor | Hover | Go to definition |
| --- | --- | --- |
| VS Code | Hover with the mouse | `F12` |
| LazyVim | `K` | `gd` |
| Plain Neovim | `K` | `:lua vim.lsp.buf.definition()` |

Hover shows `def message() -> Array<byte>`, and go-to-definition jumps to `Greeter.v3`:

```virgil
def message() -> string { return "hello, world"; }
```

## If something didn't appear

- **No error or hover?** Confirm all three files are saved in the same folder, open `.virgil-lsp.json` to check for config errors, or see [the server doesn't start](troubleshooting.md#the-server-doesnt-start).
- **Syntax errors work, but hover is empty?** Check [project selection](troubleshooting.md#the-file-is-in-no-project).

## Next steps

[Adapt `.virgil-lsp.json`](configuration.md#start-with-one-program) for your own project, or add `"virgilDependencies": ["lib/util/*.v3"]` if you use Virgil's standard library ([Virgil root](configuration.md#the-virgil-root)).
