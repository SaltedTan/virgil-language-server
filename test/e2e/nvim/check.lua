-- Copyright 2026 The Virgil Language Server Authors.
-- SPDX-License-Identifier: Apache-2.0
-- Load the documented configuration verbatim, adding only a lifecycle observer
-- before Neovim opens the fixture and starts its client.
dofile(vim.env.VIRGIL_NVIM_CONFIG)
local exits = {}
vim.lsp.config("virgil_lsp", {
  on_exit = function(code, signal, client_id)
    exits[client_id] = { code = code, signal = signal }
  end,
})
local bufnr
local uri
-- Publications in arrival order, by document URI.
local published = vim.defaulttable(function() return {} end)
local publish = vim.lsp.handlers["textDocument/publishDiagnostics"]
vim.lsp.handlers["textDocument/publishDiagnostics"] = function(err, result, ctx, config)
  if result then
    table.insert(published[result.uri], result)
  end
  return publish(err, result, ctx, config)
end

local client
-- These completions are at the end of the word, so both negotiated ranges
-- coincide. Neovim versions differ in whether they advertise this capability.
local function completion_edit(new_text, range)
  if client.capabilities.textDocument.completion.completionItem.insertReplaceSupport == true then
    return { newText = new_text, insert = range, replace = range }
  end
  return { newText = new_text, range = range }
end

-- run.sh --results sets VIRGIL_NVIM_OBSERVATIONS, and each check then appends
-- its outcome there as a JSON line, which run.sh writes into its result stream
-- (test/e2e/RESULTS.md). The IDs are coverage.json's. Every line of check()
-- after the first begin() belongs to the check that began last.
local observations = vim.env.VIRGIL_NVIM_OBSERVATIONS
  and assert(io.open(vim.env.VIRGIL_NVIM_OBSERVATIONS, "a"))
local current, started

local function now()
  local seconds, microseconds = vim.uv.gettimeofday()
  return seconds * 1000 + math.floor(microseconds / 1000)
end

local function record(entry)
  if observations then
    observations:write(vim.json.encode(entry), "\n")
    observations:flush()
  end
end

if observations then
  local root, seen, scanning = vim.fn.getpid(), {}, false
  local pending
  local timer = assert(vim.uv.new_timer())
  local command = { "ps", "-ax", "-o", "pid=,ppid=,comm=" }
  local function found(listing)
    local children = {}
    for line in listing:gmatch("[^\n]+") do
      local pid, ppid, name = line:match("^%s*(%d+)%s+(%d+)%s+(.-)%s*$")
      if pid then
        children[tonumber(ppid)] = children[tonumber(ppid)] or {}
        table.insert(children[tonumber(ppid)], { pid = tonumber(pid), name = name:gsub("^.*/", "") })
      end
    end
    local todo = { root }
    while #todo > 0 do
      for _, child in ipairs(children[table.remove(todo)] or {}) do
        if not seen[child.pid] and child.name:find("virgil-lsp", 1, true) then
          seen[child.pid] = true
          record({ process = child.pid, name = child.name })
        end
        table.insert(todo, child.pid)
      end
    end
  end
  local function scan()
    if scanning or timer:is_closing() then return end
    scanning = true
    local ok, handle = pcall(vim.system, command, { text = true }, function(result)
      vim.schedule(function()
        scanning = false
        if result.code == 0 then pcall(found, result.stdout) end
      end)
    end)
    if ok then pending = handle else scanning = false end
  end
  timer:start(0, 500, vim.schedule_wrap(scan))
  vim.api.nvim_create_autocmd("LspAttach", { callback = scan })
  vim.api.nvim_create_autocmd("VimLeavePre", { callback = function()
    timer:stop()
    timer:close()
    if pending then
      local result = pending:wait(2000)
      if result.code == 0 then found(result.stdout) end
    end
    local result = vim.system(command, { text = true }):wait(2000)
    if result.code == 0 then found(result.stdout) end
  end })
end

local function begin(id)
  assert(current == nil, tostring(current) .. " did not end before " .. id)
  current, started = id, now()
end

local function passed(observation)
  record({ id = current, status = "pass", startedAt = started, endedAt = now(), observation = observation })
  current = nil
end

local function wait_for(description, predicate, timeout)
  assert(vim.wait(timeout or 10000, predicate, 10), "timed out waiting for " .. description)
end

local function latest(target)
  local list = published[target]
  return list[#list]
end

local function codes(publication)
  local result = {}
  for _, d in ipairs(publication.diagnostics) do
    result[#result + 1] = d.code
  end
  return table.concat(result, ",")
end

local function symbols()
  local response, err = client:request_sync(
    "textDocument/documentSymbol", { textDocument = { uri = uri } }, 10000, bufnr
  )
  assert(response, "documentSymbol failed: " .. vim.inspect(err))
  assert(not response.err, "documentSymbol error: " .. vim.inspect(response.err))
  assert(type(response.result) == "table", "documentSymbol did not return an array")
  return response.result
end

local function check()
  begin("nvim.startup.attach")
  bufnr = vim.api.nvim_get_current_buf()
  uri = vim.uri_from_bufnr(bufnr)
  local publications = published[uri]
  wait_for("client attachment", function()
    client = vim.lsp.get_clients({ bufnr = bufnr, name = "virgil_lsp" })[1]
    return client and client.initialized
  end)
  assert(client.config.root_dir == vim.fs.dirname(vim.api.nvim_buf_get_name(bufnr)),
    "root_dir was not discovered from the fixture's .virgil-lsp.json")
  assert(client.server_info and client.server_info.name == "virgil-lsp", "unexpected serverInfo")
  passed("virgil_lsp initialized on bad.v3, with the root of the fixture's .virgil-lsp.json and serverInfo virgil-lsp")

  begin("nvim.diagnostics.parser")
  wait_for("published parser diagnostic", function()
    return #publications > 0 and #vim.diagnostic.get(bufnr) > 0
  end)
  local initial = publications[#publications]
  assert(#initial.diagnostics == 1, "expected exactly one parser diagnostic")
  local diagnostic = initial.diagnostics[1]
  assert(diagnostic.source == "aeneas" and diagnostic.message == "invalid start of expression",
    "unexpected diagnostic: " .. vim.inspect(diagnostic))
  assert(diagnostic.severity == vim.lsp.protocol.DiagnosticSeverity.Error, "expected error severity")
  assert(diagnostic.range.start.line == 2 and diagnostic.range.start.character == 26,
    "unexpected parser diagnostic position: " .. vim.inspect(diagnostic.range))
  passed("bad.v3 published one aeneas error, invalid start of expression, at line 3, column 27")
  begin("nvim.symbols.broken-empty")
  assert(#symbols() == 0, "broken source should have no document symbols")
  passed("bad.v3 had no document symbols")

  -- nvim.diagnostics.semicolon-fix: exact versioned edit from the published error.
  begin("nvim.diagnostics.semicolon-fix")
  assert(vim.deep_equal(client.server_capabilities.codeActionProvider, { codeActionKinds = { "quickfix" } }))
  vim.cmd.edit(vim.fn.fnameescape(vim.fs.joinpath(client.config.root_dir, "semicolon.v3")))
  local semicolon_buf = vim.api.nvim_get_current_buf()
  local semicolon_uri = vim.uri_from_bufnr(semicolon_buf)
  wait_for("semicolon diagnostic", function()
    local last = latest(semicolon_uri)
    return last and #last.diagnostics == 1
  end)
  local semicolon_publication = latest(semicolon_uri)
  local semicolon_diagnostic = semicolon_publication.diagnostics[1]
  assert(semicolon_diagnostic.message == '\";\" expected', vim.inspect(semicolon_diagnostic))
  local fixes, fix_err = client:request_sync("textDocument/codeAction", {
    textDocument = { uri = semicolon_uri }, range = semicolon_diagnostic.range,
    context = { diagnostics = { semicolon_diagnostic }, only = { "quickfix" } },
  }, 10000, semicolon_buf)
  local point = { line = 2, character = 10 }
  assert(fixes and not fixes.err and vim.deep_equal(fixes.result, { {
    title = 'Insert missing ";"', kind = "quickfix", isPreferred = true,
    diagnostics = { semicolon_diagnostic }, edit = { documentChanges = { {
      textDocument = { uri = semicolon_uri, version = semicolon_publication.version },
      edits = { { range = { start = point, ["end"] = point }, newText = ";" } },
    } } },
  } }), "unexpected semicolon fix: " .. vim.inspect(fix_err or fixes))
  vim.lsp.util.apply_workspace_edit(fixes.result[1].edit, client.offset_encoding)
  wait_for("cleared semicolon diagnostic", function()
    return #latest(semicolon_uri).diagnostics == 0
  end)
  assert(vim.api.nvim_buf_get_lines(semicolon_buf, 2, 3, true)[1] == "\t\treturn 1; // insert before this comment")
  print("PASS: nvim.diagnostics.semicolon-fix")
  vim.api.nvim_set_current_buf(bufnr)
  passed('the quick fix inserted ";" at the published version, and the diagnostic cleared')

  -- An unsaved buffer edit must drive didChange, clear diagnostics, and update
  -- the outline. No direct RPC didOpen/didChange calls bypass the editor client.
  begin("nvim.diagnostics.unsaved-clear")
  local before_edit = #publications
  vim.api.nvim_buf_set_lines(bufnr, 0, -1, false, { "component C { def value = 1; }", "type V { case A(x: int); }" })
  wait_for("published empty diagnostics after the edit", function()
    local last = publications[#publications]
    return #publications > before_edit and #last.diagnostics == 0
      and last.version > initial.version and #vim.diagnostic.get(bufnr) == 0
  end)
  passed("the unsaved fix published no diagnostics for a newer version, and vim.diagnostic had none")
  begin("nvim.symbols.hierarchy")
  local outline = symbols()
  assert(#outline == 2 and outline[1].name == "C"
    and outline[1].kind == vim.lsp.protocol.SymbolKind.Namespace
    and outline[2].name == "V" and outline[2].kind == vim.lsp.protocol.SymbolKind.Class,
    "expected component C (kind 3) and variant V (kind 5): " .. vim.inspect(outline))
  -- A variant's case is its child, and selects its own name.
  local case = outline[2].children and outline[2].children[1]
  assert(#outline[2].children == 1 and case.name == "A"
    and case.kind == vim.lsp.protocol.SymbolKind.EnumMember
    and case.selectionRange.start.line == 1 and case.selectionRange.start.character == 14
    and case.selectionRange["end"].line == 1 and case.selectionRange["end"].character == 15,
    "expected case A (kind 22) of V: " .. vim.inspect(outline[2]))
  passed("document symbols were the component C and the variant V, with its case A selecting A's name")

  begin("nvim.folding-ranges.response")
  vim.cmd.edit(vim.fs.joinpath(client.config.root_dir, "folding.v3"))
  local folding_buf = vim.api.nvim_get_current_buf()
  wait_for("client attachment to folding.v3", function()
    return vim.lsp.buf_is_attached(folding_buf, client.id)
  end)
  local folding = client:request_sync("textDocument/foldingRange", {
    textDocument = { uri = vim.uri_from_bufnr(folding_buf) },
  }, 10000, folding_buf)
  assert(folding and not folding.err, vim.inspect(folding))
  local expected_folds = {
    { startLine = 0, endLine = 1, kind = "comment" },
    { startLine = 3, endLine = 14 }, { startLine = 4, endLine = 9 },
    { startLine = 5, endLine = 6 }, { startLine = 7, endLine = 8 },
    { startLine = 11, endLine = 12, kind = "comment" },
    { startLine = 13, endLine = 14, kind = "comment" },
  }
  assert(vim.deep_equal(folding.result, expected_folds), "unexpected folds: " .. vim.inspect(folding))
  wait_for("foldexpr inside a method and its if block", function()
    return vim.lsp.foldexpr(7) == "<3"
  end)
  print("PASS: nvim.folding-ranges.response")
  passed("foldingRange returned the 7 expected ranges in folding.v3, and vim.lsp.foldexpr() gave <3 in the if block")
  begin("nvim.selection-ranges.response")
  local selections = client:request_sync("textDocument/selectionRange", {
    textDocument = { uri = vim.uri_from_bufnr(folding_buf) },
    positions = { { line = 6, character = 8 } },
  }, 10000, folding_buf)
  assert(selections and not selections.err and #selections.result == 1, vim.inspect(selections))
  local chain, selection = {}, selections.result[1]
  while selection do
    local r = selection.range
    chain[#chain + 1] = { r.start.line, r.start.character, r["end"].line, r["end"].character }
    selection = selection.parent
  end
  local expected_selections = {{6, 6, 6, 12}, {6, 6, 6, 13}, {5, 14, 7, 5}, {5, 4, 9, 5}, {4, 12, 10, 3}, {4, 2, 10, 3}, {4, 2, 14, 11}, {3, 16, 15, 1}, {3, 0, 15, 1}, {0, 0, 16, 0}}
  assert(vim.deep_equal(chain, expected_selections), "unexpected selections: " .. vim.inspect(chain))
  print("PASS: nvim.selection-ranges.response")
  vim.api.nvim_set_current_buf(bufnr)
  passed("selectionRange returned the expected chain of 10 ranges from return to the whole of folding.v3")

  -- The fixture's project uses lib/util through virgilDependencies. run.sh sets
  -- VIRGIL_LOC to the pinned checkout, which the configuration passes on as
  -- initializationOptions.virgilRoot, so the project is valid and analyzed.
  begin("nvim.configuration.valid-root")
  local root = client.config.root_dir
  local config_uri = vim.uri_from_fname(vim.fs.joinpath(root, ".virgil-lsp.json"))
  assert(client.config.init_options.virgilRoot == vim.env.VIRGIL_LOC,
    "virgilRoot was not taken from VIRGIL_LOC: " .. vim.inspect(client.config.init_options))
  wait_for("published configuration diagnostics", function() return latest(config_uri) ~= nil end)
  assert(#latest(config_uri).diagnostics == 0,
    "unexpected configuration diagnostics: " .. codes(latest(config_uri)))
  passed("initializationOptions.virgilRoot was VIRGIL_LOC, and .virgil-lsp.json had no diagnostics")
  begin("nvim.diagnostics.semantic")
  vim.cmd.edit(vim.fs.joinpath(root, "words", "Words.v3"))
  local words_uri = vim.uri_from_bufnr(0)
  -- Only a program that resolves StringBuilder from lib/util has this single error.
  -- The project's first analysis publishes it for the closed file, without a
  -- version; wait for an analysis of the open buffer, whose publication has
  -- its version, so that the server has the document open before the
  -- requests below. A request about a closed file waits for a complete
  -- analysis. If the client opens it during the wait and it is still open
  -- when the wait ends, the request gets its method's reply for a changed
  -- document.
  wait_for("semantic diagnostics for words/Words.v3", function()
    local last = latest(words_uri)
    return last ~= nil and last.version ~= nil and #last.diagnostics > 0
  end, 40000)
  local semantic = latest(words_uri).diagnostics
  assert(#semantic == 1 and semantic[1].code == "TypeError"
    and semantic[1].message == "expected int in var initialization, got Array<byte>",
    "unexpected semantic diagnostics: " .. vim.inspect(semantic))
  passed("words/Words.v3 published one TypeError: expected int in var initialization, got Array<byte>")

  -- Go to definition from that analysis: StringBuilder resolves to its class in
  -- the closed lib/util file, which the server reads again to convert the range.
  begin("nvim.definition.response")
  local words_buf = vim.api.nvim_get_current_buf()
  local use_line = 6
  -- The line is ASCII, so a byte index is a UTF-16 character offset.
  local start = vim.api.nvim_buf_get_lines(words_buf, use_line, use_line + 1, true)[1]:find("StringBuilder", 1, true)
  local response, err = client:request_sync("textDocument/definition", {
    textDocument = { uri = words_uri }, position = { line = use_line, character = start - 1 },
  }, 10000, words_buf)
  assert(response and not response.err, "definition failed: " .. vim.inspect(err or response.err))
  local location = response.result
  local library = vim.fs.joinpath(vim.env.VIRGIL_LOC, "lib", "util", "StringBuilder.v3")
  local class_line
  for i, text in ipairs(vim.fn.readfile(library)) do
    if not class_line and text:find("^class StringBuilder") then class_line = i - 1 end
  end
  assert(location and location.uri and vim.uri_to_fname(location.uri) == library
    and location.range.start.line == class_line and location.range.start.character == 6
    and location.range["end"].line == class_line and location.range["end"].character == 19,
    "unexpected definition: " .. vim.inspect(location))
  passed("the definition of StringBuilder was the name of its class in lib/util/StringBuilder.v3")

  begin("nvim.inlay-hints.response")
  vim.cmd.edit(vim.fn.fnameescape(vim.fs.joinpath(root, "words", "Inlay.v3")))
  local inlay_buf = vim.api.nvim_get_current_buf()
  vim.lsp.inlay_hint.enable(true, { bufnr = inlay_buf })
  wait_for("inlay hints through Neovim", function()
    return #vim.lsp.inlay_hint.get({ bufnr = inlay_buf }) == 2
  end)
  local hints = vim.lsp.inlay_hint.get({ bufnr = inlay_buf })
  table.sort(hints, function(a, b) return a.inlay_hint.position.character < b.inlay_hint.position.character end)
  -- Neovim stores received UTF-16 positions as buffer byte columns.
  local function position(hint)
    local p = hint.inlay_hint.position
    local text = vim.api.nvim_buf_get_lines(0, p.line, p.line + 1, true)[1]
    return { line = p.line, character = vim.str_utfindex(text, "utf-16", p.character) }
  end
  assert(vim.deep_equal(position(hints[1]), { line = 4, character = 33 })
    and hints[1].inlay_hint.label[1].value == ": int" and hints[1].inlay_hint.kind == 1, vim.inspect(hints))
  assert(vim.deep_equal(position(hints[2]), { line = 4, character = 41 })
    and hints[2].inlay_hint.label == "count:" and hints[2].inlay_hint.kind == 2, vim.inspect(hints))
  passed('the inlay hints of words/Inlay.v3 were ": int" at UTF-16 position 4:33 and "count:" at 4:41')

  -- Neovim requests semantic tokens by itself. Each token found at some byte
  -- of the buffer, in order, with its UTF-16 column and length, type, and
  -- modifiers. int, a built-in type, has none.
  begin("nvim.semantic-tokens.response")
  local function semantic_tokens()
    local found, seen = {}, {}
    for row, text in ipairs(vim.api.nvim_buf_get_lines(inlay_buf, 0, -1, true)) do
      for col = 0, #text - 1 do
        for _, token in ipairs(vim.lsp.semantic_tokens.get_at_pos(inlay_buf, row - 1, col) or {}) do
          local key = token.line .. ":" .. token.start_col
          if not seen[key] then
            seen[key] = true
            local modifiers = vim.tbl_keys(token.modifiers)
            table.sort(modifiers)
            local start = vim.str_utfindex(text, "utf-16", token.start_col)
            found[#found + 1] = { token.line, start, vim.str_utfindex(text, "utf-16", token.end_col) - start,
              token.type, modifiers }
          end
        end
      end
    end
    return found
  end
  local expected_tokens = {
    { 2, 10, 5, "namespace", { "declaration" } },
    { 3, 6, 4, "function", { "declaration" } },
    { 3, 11, 5, "parameter", { "declaration" } },
    { 3, 39, 5, "parameter", {} },
    { 4, 6, 3, "function", { "declaration" } },
    { 4, 28, 5, "variable", { "declaration" } },
    { 4, 36, 4, "function", {} },
  }
  wait_for("semantic tokens through Neovim", function() return #semantic_tokens() == #expected_tokens end)
  assert(vim.deep_equal(semantic_tokens(), expected_tokens), vim.inspect(semantic_tokens()))
  print("PASS: nvim.semantic-tokens.response")
  vim.api.nvim_set_current_buf(words_buf)
  passed("the semantic tokens of words/Inlay.v3 were the 7 expected tokens, and int had none")

  -- The puts call returns StringBuilder; the local line has built-in int.
  begin("nvim.type-definition.response")
  local type_column = vim.api.nvim_buf_get_lines(words_buf, use_line, use_line + 1, true)[1]:find(".puts(", 1, true)
  response, err = client:request_sync("textDocument/typeDefinition", {
    textDocument = { uri = words_uri }, position = { line = use_line, character = type_column },
  }, 10000, words_buf)
  assert(response and not response.err and vim.deep_equal(response.result, location),
    "unexpected type definition: " .. vim.inspect(err or response))
  response, err = client:request_sync("textDocument/typeDefinition", {
    textDocument = { uri = words_uri }, position = { line = use_line, character = 6 },
  }, 10000, words_buf)
  assert(response and not response.err and (response.result == nil or response.result == vim.NIL),
    "built-in int must have no type definition: " .. vim.inspect(err or response))
  passed("the type definition of the puts call was class StringBuilder's name, and the int local had none")
  begin("nvim.type-definition.jump")
  vim.api.nvim_win_set_cursor(0, { use_line + 1, type_column })
  vim.lsp.buf.type_definition()
  wait_for("type_definition to jump to StringBuilder", function()
    local cursor = vim.api.nvim_win_get_cursor(0)
    return vim.api.nvim_buf_get_name(0) == library and cursor[1] == class_line + 1 and cursor[2] == 6
  end)
  vim.api.nvim_set_current_buf(words_buf)
  passed("vim.lsp.buf.type_definition() jumped from the puts call to class StringBuilder's name")

  -- Hover over the same use shows the class's signature in a Virgil code block,
  -- then the comment above the class in the closed library file.
  begin("nvim.hover.response")
  response, err = client:request_sync("textDocument/hover", {
    textDocument = { uri = words_uri }, position = { line = use_line, character = start - 1 },
  }, 10000, words_buf)
  assert(response and not response.err, "hover failed: " .. vim.inspect(err or response.err))
  local hover = response.result
  assert(hover and hover.contents and hover.contents.kind == "markdown"
    and vim.startswith(hover.contents.value, "```virgil\nclass StringBuilder\n```\n\nUtility for building")
    and hover.range.start.line == use_line and hover.range.start.character == start - 1
    and hover.range["end"].line == use_line and hover.range["end"].character == start - 1 + #"StringBuilder",
    "unexpected hover: " .. vim.inspect(hover))
  passed("the hover showed class StringBuilder in a virgil code block and its comment, with the use's range")

  -- Signature help just after the ( of .puts(a) on the same line shows the
  -- method's label with its one parameter as label offsets, which Neovim
  -- supports. The fixture's type error leaves the program parsed and analyzed.
  begin("nvim.signature.complete")
  local puts = vim.api.nvim_buf_get_lines(words_buf, use_line, use_line + 1, true)[1]:find(".puts(", 1, true)
  response, err = client:request_sync("textDocument/signatureHelp", {
    textDocument = { uri = words_uri }, position = { line = use_line, character = puts - 1 + #".puts(" },
  }, 10000, words_buf)
  assert(response and not response.err, "signature help failed: " .. vim.inspect(err or response.err))
  local help = response.result
  local signature = help and help.signatures and help.signatures[1]
  assert(signature and #help.signatures == 1 and help.activeSignature == 0 and help.activeParameter == 0
    and signature.label == "def puts(s: Array<byte>) -> this"
    and #signature.parameters == 1 and vim.deep_equal(signature.parameters[1].label, { 9, 23 }),
    "unexpected signature help: " .. vim.inspect(help))
  passed("the signature help was def puts(s: Array<byte>) -> this, with its parameter, at offsets 9 to 23, active")

  -- Workspace symbols come from the same analysis: join, which nothing uses,
  -- is a method in the project's own words/Words.v3.
  begin("nvim.workspace-symbols.join")
  response, err = client:request_sync("workspace/symbol", { query = "join" }, 10000, words_buf)
  assert(response and not response.err, "workspace/symbol failed: " .. vim.inspect(err or response.err))
  local symbol = response.result and response.result[1]
  assert(symbol and symbol.name == "join" and symbol.kind == vim.lsp.protocol.SymbolKind.Method
    and vim.uri_to_fname(symbol.location.uri) == vim.api.nvim_buf_get_name(words_buf)
    and symbol.location.range.start.line == 5 and symbol.location.range.start.character == 5
    and symbol.location.range["end"].line == 5 and symbol.location.range["end"].character == 9,
    "unexpected workspace symbol: " .. vim.inspect(symbol))
  passed("the first workspace symbol for join was the method join in words/Words.v3, with its range")

  -- The references of the same class, with its declaration: the use, the
  -- class's name, and uses in other closed lib/util files, which the server
  -- reads again. Each spells the name, in order of path and then position.
  begin("nvim.references.library")
  response, err = client:request_sync("textDocument/references", {
    textDocument = { uri = words_uri }, position = { line = use_line, character = start - 1 },
    context = { includeDeclaration = true },
  }, 10000, words_buf)
  assert(response and not response.err, "references failed: " .. vim.inspect(err or response.err))
  local references = response.result or {}
  local found_use, found_class, previous = false, false, nil
  local library_files = {}
  for _, location in ipairs(references) do
    local file, range = vim.uri_to_fname(location.uri), location.range
    local text = file == vim.api.nvim_buf_get_name(words_buf)
      and vim.api.nvim_buf_get_lines(words_buf, range.start.line, range.start.line + 1, true)[1]
      or vim.fn.readfile(file)[range.start.line + 1]
    local first = vim.str_byteindex(text, "utf-16", range.start.character, false)
    local key = { file, range.start.line, range.start.character }
    assert(range["end"].line == range.start.line
      and text:sub(first + 1, first + #"StringBuilder") == "StringBuilder"
      and vim.str_utfindex(text, "utf-16", first + #"StringBuilder", false) == range["end"].character,
      "a reference does not spell StringBuilder: " .. vim.inspect(location))
    assert(previous == nil or previous[1] < key[1] or (previous[1] == key[1]
      and (previous[2] < key[2] or (previous[2] == key[2] and previous[3] < key[3]))),
      "references out of order or repeated: " .. vim.inspect(references))
    previous = key
    if file == vim.api.nvim_buf_get_name(words_buf) then
      assert(not found_use and range.start.line == use_line and range.start.character == start - 1,
        "unexpected reference in words/Words.v3: " .. vim.inspect(location))
      found_use = true
    else
      assert(vim.startswith(file, vim.fs.joinpath(vim.env.VIRGIL_LOC, "lib", "util") .. "/"),
        "a reference outside the project: " .. vim.inspect(location))
      library_files[file] = true
      found_class = found_class or (file == library and range.start.line == class_line and range.start.character == 6)
    end
  end
  assert(found_use and found_class and vim.tbl_count(library_files) > 1,
    "unexpected references: " .. vim.inspect(references))
  passed(string.format("the %d references of StringBuilder were sorted, each spelled the name, and were the use, "
    .. "the class's name, and uses in %d lib/util files", #references, vim.tbl_count(library_files)))

  -- nvim.document-highlight.response: only this document's StringBuilder use.
  begin("nvim.document-highlight.response")
  response, err = client:request_sync("textDocument/documentHighlight", {
    textDocument = { uri = words_uri }, position = { line = use_line, character = start - 1 },
  }, 10000, words_buf)
  assert(response and not response.err, "document highlights failed: " .. vim.inspect(err or response.err))
  assert(vim.deep_equal(response.result, {
    { kind = 2, range = {
      start = { line = use_line, character = start - 1 },
      ["end"] = { line = use_line, character = start - 1 + #"StringBuilder" },
    } },
  }), "unexpected document highlights: " .. vim.inspect(response.result))
  local highlight_uri = vim.uri_from_fname(vim.fs.joinpath(root, "words", "Highlights.v3"))
  response, err = client:request_sync("textDocument/documentHighlight", {
    textDocument = { uri = highlight_uri }, position = { line = 5, character = 2 },
  }, 10000, words_buf)
  assert(response and not response.err, "highlight kinds failed: " .. vim.inspect(err or response.err))
  local want = {}
  for _, spot in ipairs({ { 4, 6, 1 }, { 5, 2, 3 }, { 5, 10, 2 }, { 6, 2, 3 }, { 7, 9, 2 } }) do
    want[#want + 1] = { kind = spot[3], range = {
      start = { line = spot[1], character = spot[2] },
      ["end"] = { line = spot[1], character = spot[2] + #"count" },
    } }
  end
  assert(vim.deep_equal(response.result, want), "unexpected highlight kinds: " .. vim.inspect(response.result))
  print("PASS: nvim.document-highlight.response")
  passed("the highlights were the one Read use of StringBuilder, and the 5 expected kinds of count in Highlights.v3")

  -- nvim.implementation.response: Shape's subclasses, directly and
  -- transitively, and the methods that override its area, by offset; the
  -- unextended Circle has none.
  begin("nvim.implementation.response")
  local shapes = vim.fs.joinpath(root, "words", "Shapes.v3")
  local shapes_uri = vim.uri_from_fname(shapes)
  local function implementations(line, character)
    response, err = client:request_sync("textDocument/implementation", {
      textDocument = { uri = shapes_uri }, position = { line = line, character = character },
    }, 10000, words_buf)
    assert(response and not response.err, "implementation failed: " .. vim.inspect(err or response.err))
    return response.result
  end
  local function names(spots)
    local result = {}
    for _, spot in ipairs(spots) do
      result[#result + 1] = { uri = shapes_uri, range = {
        start = { line = spot[1], character = spot[2] }, ["end"] = { line = spot[1], character = spot[3] },
      } }
    end
    return result
  end
  local subclasses = implementations(4, 6)
  assert(vim.deep_equal(subclasses, names({ { 7, 6, 13 }, { 10, 6, 12 }, { 11, 6, 12 } })),
    "unexpected implementations of Shape: " .. vim.inspect(subclasses))
  local overrides = implementations(5, 5)
  assert(vim.deep_equal(overrides, names({ { 8, 5, 9 }, { 12, 5, 9 } })),
    "unexpected implementations of Shape.area: " .. vim.inspect(overrides))
  local none = implementations(11, 6)
  assert(vim.deep_equal(none, {}), "the unextended Circle has implementations: " .. vim.inspect(none))
  print("PASS: nvim.implementation.response")
  passed("Shape's implementations were Polygon, Square, and Circle, its area's were the two overrides, "
    .. "and Circle had none")

  -- nvim.implementation.jump: Polygon's one subclass is Square. Before Neovim
  -- 0.13, vim.lsp.buf.implementation() jumps to a single result directly; from
  -- 0.13, it populates the Implementation quickfix list and opens it instead.
  begin("nvim.implementation.jump")
  vim.cmd.edit(shapes)
  local shapes_buf = vim.api.nvim_get_current_buf()
  wait_for("Shapes.v3 attachment", function() return vim.lsp.buf_is_attached(shapes_buf, client.id) end)
  vim.api.nvim_win_set_cursor(0, { 8, 6 })
  if vim.fn.has("nvim-0.13") == 1 then
    vim.fn.setqflist({}, " ", { title = "before implementation" })
    vim.lsp.buf.implementation()
    wait_for("implementation quickfix list with Square", function()
      return vim.fn.getqflist({ title = 0 }).title == "Implementation"
    end)
    local items = vim.fn.getqflist()
    assert(#items == 1 and vim.api.nvim_buf_get_name(items[1].bufnr) == shapes
      and items[1].lnum == 11 and items[1].col == 7,
      "unexpected implementation quickfix list: " .. vim.inspect(items))
    assert(vim.fn.getqflist({ winid = 0 }).winid ~= 0, "implementation quickfix window did not open")
    vim.cmd.cclose()
    vim.cmd.cfirst()
    local cursor = vim.api.nvim_win_get_cursor(0)
    assert(vim.api.nvim_get_current_buf() == shapes_buf and cursor[1] == 11 and cursor[2] == 6,
      "unexpected cursor after implementation quickfix jump: " .. vim.inspect(cursor))
  else
    vim.lsp.buf.implementation()
    wait_for("implementation to jump to Square", function()
      local cursor = vim.api.nvim_win_get_cursor(0)
      return vim.api.nvim_get_current_buf() == shapes_buf and cursor[1] == 11 and cursor[2] == 6
    end)
  end
  vim.api.nvim_set_current_buf(words_buf)
  print("PASS: nvim.implementation.jump")
  passed(vim.fn.has("nvim-0.13") == 1
    and "vim.lsp.buf.implementation() listed Square in the Implementation quickfix list and :cfirst jumped to it in words/Shapes.v3"
    or "vim.lsp.buf.implementation() jumped from Polygon to Square in words/Shapes.v3")

  -- nvim.type-hierarchy.response: Polygon's item, with its declaration's
  -- range and the data that later requests resolve, and one level up and
  -- down from it, through the items the server gave; Shape's subtypes are
  -- Polygon and Circle.
  begin("nvim.type-hierarchy.response")
  local function hierarchy(method, params)
    response, err = client:request_sync(method, params, 10000, words_buf)
    assert(response and not response.err, method .. " failed: " .. vim.inspect(err or response.err))
    return response.result
  end
  local function item(name, detail, first, last, character)
    local selection = {
      start = { line = first, character = 6 }, ["end"] = { line = first, character = 6 + #name },
    }
    return {
      name = name, kind = 5, detail = detail, uri = shapes_uri,
      range = { start = { line = first, character = 0 }, ["end"] = { line = last, character = character } },
      selectionRange = selection,
      data = { uri = shapes_uri, position = selection.start, name = name, kind = "class" },
    }
  end
  local polygon = item("Polygon", "class Polygon extends Shape", 7, 9, 1)
  local shape = item("Shape", "class Shape", 4, 6, 1)
  local prepared = hierarchy("textDocument/prepareTypeHierarchy", {
    textDocument = { uri = shapes_uri }, position = { line = 7, character = 6 },
  })
  assert(vim.deep_equal(prepared, { polygon }), "unexpected item for Polygon: " .. vim.inspect(prepared))
  local supertypes = hierarchy("typeHierarchy/supertypes", { item = prepared[1] })
  assert(vim.deep_equal(supertypes, { shape }), "unexpected supertypes of Polygon: " .. vim.inspect(supertypes))
  local subtypes = hierarchy("typeHierarchy/subtypes", { item = prepared[1] })
  assert(vim.deep_equal(subtypes, { item("Square", "class Square extends Polygon", 10, 10, 32) }),
    "unexpected subtypes of Polygon: " .. vim.inspect(subtypes))
  subtypes = hierarchy("typeHierarchy/subtypes", { item = supertypes[1] })
  assert(vim.deep_equal(subtypes, { polygon, item("Circle", "class Circle extends Shape", 11, 13, 1) }),
    "unexpected subtypes of Shape: " .. vim.inspect(subtypes))
  print("PASS: nvim.type-hierarchy.response")
  passed("Polygon's item, its supertype Shape, its subtype Square, and Shape's subtypes Polygon and Circle were exact")

  -- nvim.type-hierarchy.quickfix: the client's own command lists Polygon's
  -- one subtype, Square, at its declaration.
  begin("nvim.type-hierarchy.quickfix")
  vim.api.nvim_set_current_buf(shapes_buf)
  vim.api.nvim_win_set_cursor(0, { 8, 6 })
  vim.fn.setqflist({}, " ", { title = "before the type hierarchy" })
  vim.lsp.buf.typehierarchy("subtypes")
  wait_for("the type hierarchy quickfix list", function()
    return vim.fn.getqflist({ title = 0 }).title == "LSP type hierarchy"
  end)
  local entries = vim.fn.getqflist()
  assert(#entries == 1 and vim.api.nvim_buf_get_name(entries[1].bufnr) == shapes and entries[1].lnum == 11
    and entries[1].col == 1 and entries[1].text == "Square class Square extends Polygon",
    "unexpected type hierarchy quickfix list: " .. vim.inspect(entries))
  vim.cmd.cclose()
  vim.api.nvim_set_current_buf(words_buf)
  print("PASS: nvim.type-hierarchy.quickfix")
  passed("the type hierarchy quickfix list had one entry, Square with its detail, at line 11, column 1")

  -- nvim.call-hierarchy.response: square's item, prepared from a call, its
  -- two callers, one of which calls it twice, and the calls out of that
  -- caller, through the items the server gave.
  begin("nvim.call-hierarchy.response")
  local calls = vim.fs.joinpath(root, "words", "Calls.v3")
  local calls_uri = vim.uri_from_fname(calls)
  local function call_item(name, detail, line, last)
    local selection = {
      start = { line = line, character = 5 }, ["end"] = { line = line, character = 5 + #name },
    }
    return {
      name = name, kind = 6, detail = detail, uri = calls_uri,
      range = { start = { line = line, character = 1 }, ["end"] = { line = line, character = last } },
      selectionRange = selection,
      data = {
        uri = calls_uri, position = selection.start, name = name, kind = "method", container = "CallFixture",
      },
    }
  end
  local function from(line, character)
    return {
      start = { line = line, character = character }, ["end"] = { line = line, character = character + 6 },
    }
  end
  local square = call_item("square", "def square(x: int) -> int", 5, 44)
  local sum_squares = call_item("sumSquares", "def sumSquares(a: int, b: int) -> int", 6, 72)
  local cube = call_item("cube", "def cube(x: int) -> int", 7, 50)
  local prepared_calls = hierarchy("textDocument/prepareCallHierarchy", {
    textDocument = { uri = calls_uri }, position = { line = 7, character = 35 },
  })
  assert(vim.deep_equal(prepared_calls, { square }), "unexpected item for square: " .. vim.inspect(prepared_calls))
  local incoming = hierarchy("callHierarchy/incomingCalls", { item = prepared_calls[1] })
  assert(vim.deep_equal(incoming, {
    { from = sum_squares, fromRanges = { from(6, 48), from(6, 60) } },
    { from = cube, fromRanges = { from(7, 34) } },
  }), "unexpected incoming calls of square: " .. vim.inspect(incoming))
  local outgoing = hierarchy("callHierarchy/outgoingCalls", { item = incoming[1].from })
  assert(vim.deep_equal(outgoing, { { to = square, fromRanges = { from(6, 48), from(6, 60) } } }),
    "unexpected outgoing calls of sumSquares: " .. vim.inspect(outgoing))
  outgoing = hierarchy("callHierarchy/outgoingCalls", { item = prepared_calls[1] })
  assert(vim.deep_equal(outgoing, {}), "unexpected outgoing calls of square: " .. vim.inspect(outgoing))
  print("PASS: nvim.call-hierarchy.response")
  passed("square's item, its callers sumSquares and cube, and the calls out of sumSquares and square were exact")

  -- nvim.call-hierarchy.quickfix: the client's own command lists the three
  -- calls of square, each at its callee's name, under its caller's name.
  begin("nvim.call-hierarchy.quickfix")
  vim.cmd.edit(vim.fn.fnameescape(calls))
  local calls_buf = vim.api.nvim_get_current_buf()
  wait_for("Calls.v3 attachment", function() return vim.lsp.buf_is_attached(calls_buf, client.id) end)
  vim.api.nvim_win_set_cursor(0, { 6, 5 })
  vim.fn.setqflist({}, " ", { title = "before the call hierarchy" })
  vim.lsp.buf.incoming_calls()
  wait_for("the call hierarchy quickfix list", function()
    return vim.fn.getqflist({ title = 0 }).title == "LSP call hierarchy"
  end)
  entries = vim.fn.getqflist()
  local listed = {}
  for _, entry in ipairs(entries) do
    listed[#listed + 1] = { vim.api.nvim_buf_get_name(entry.bufnr), entry.lnum, entry.col, entry.text }
  end
  assert(vim.deep_equal(listed, {
    { calls, 7, 49, "sumSquares" }, { calls, 7, 61, "sumSquares" }, { calls, 8, 35, "cube" },
  }), "unexpected call hierarchy quickfix list: " .. vim.inspect(listed))
  vim.cmd.cclose()
  vim.api.nvim_set_current_buf(words_buf)
  print("PASS: nvim.call-hierarchy.quickfix")
  passed("the call hierarchy quickfix list had the three calls of square, two under sumSquares and one under cube")

  -- Rename needs a program that verifies, so an unsaved edit fixes the type
  -- error first. The client's own rename, with its prepareRename and the
  -- server's versioned edit, renames both uses of the local line, and one
  -- undo restores them; a second restores the type error.
  begin("nvim.rename.apply-undo")
  local original = vim.api.nvim_buf_get_lines(words_buf, 0, -1, true)
  vim.api.nvim_buf_set_lines(words_buf, 6, 8, true, {
    "\t\tvar line = StringBuilder.new().puts(a).putc(' ').puts(b).toString();",
    "\t\treturn line.length;",
  })
  local fixed = vim.api.nvim_buf_get_lines(words_buf, 0, -1, true)
  -- Edits from one script share an undo block unless it is closed, as a
  -- user's separate commands are.
  vim.o.undolevels = vim.o.undolevels
  local notified, notify = {}, vim.notify
  vim.notify = function(message, ...)
    notified[#notified + 1] = message
    return notify(message, ...)
  end
  vim.api.nvim_win_set_cursor(0, { use_line + 1, 6 })
  vim.lsp.buf.rename("text", { bufnr = words_buf })
  assert(vim.wait(40000, function()
    local lines = vim.api.nvim_buf_get_lines(words_buf, 6, 8, true)
    return lines[1] == "\t\tvar text = StringBuilder.new().puts(a).putc(' ').puts(b).toString();"
      and lines[2] == "\t\treturn text.length;"
  end, 10), "the rename was not applied: " .. vim.inspect(notified))
  vim.notify = notify
  vim.o.undolevels = vim.o.undolevels
  vim.cmd("silent undo")
  assert(vim.deep_equal(vim.api.nvim_buf_get_lines(words_buf, 0, -1, true), fixed),
    "undo did not restore the renamed local")
  vim.cmd("silent undo")
  assert(vim.deep_equal(vim.api.nvim_buf_get_lines(words_buf, 0, -1, true), original),
    "undo did not restore the type error")
  passed("vim.lsp.buf.rename() renamed both uses of line to text, one undo restored them, and another the type error")

  -- Completion takes its keywords from the unsaved text alone, which no
  -- longer parses: "whi" starts a statement, so the keywords of a statement
  -- are offered, and "while" replaces just the prefix. Neovim applies the
  -- item's edit, and one undo restores the line.
  begin("nvim.completion.keyword")
  vim.api.nvim_buf_set_lines(words_buf, 7, 7, true, { "\t\twhi" })
  local typed = vim.api.nvim_buf_get_lines(words_buf, 0, -1, true)
  vim.o.undolevels = vim.o.undolevels
  response, err = client:request_sync("textDocument/completion", {
    textDocument = { uri = words_uri }, position = { line = 7, character = 5 },
  }, 10000, words_buf)
  assert(response and not response.err, "completion failed: " .. vim.inspect(err or response.err))
  local list = response.result
  local item
  for _, i in ipairs(list and list.items or {}) do
    if i.label == "while" then item = i end
  end
  assert(list and list.isIncomplete == false and item and item.kind == vim.lsp.protocol.CompletionItemKind.Keyword
    and vim.deep_equal(item.textEdit, completion_edit("while", {
      start = { line = 7, character = 2 }, ["end"] = { line = 7, character = 5 },
    })), "unexpected completion: " .. vim.inspect(list))
  vim.lsp.util.apply_text_edits({ {
    newText = item.textEdit.newText, range = item.textEdit.replace or item.textEdit.range,
  } }, words_buf, client.offset_encoding)
  assert(vim.api.nvim_buf_get_lines(words_buf, 7, 8, true)[1] == "\t\twhile",
    "the completion was not applied: " .. vim.inspect(vim.api.nvim_buf_get_lines(words_buf, 7, 8, true)))
  vim.o.undolevels = vim.o.undolevels
  vim.cmd("silent undo")
  assert(vim.deep_equal(vim.api.nvim_buf_get_lines(words_buf, 0, -1, true), typed),
    "undo did not restore the typed prefix")
  vim.api.nvim_buf_set_lines(words_buf, 7, 8, true, {})
  assert(vim.deep_equal(vim.api.nvim_buf_get_lines(words_buf, 0, -1, true), original),
    "the buffer was not restored")
  passed("completion after whi offered the keyword while, whose edit replaced the prefix; undo restored the line")

  -- It also offers the declarations in scope, from an analysis of the
  -- project with the unsaved text, repaired at the cursor: the local "line"
  -- is nearest, so it is ranked first, then the parameters, "this", and the
  -- component's method. Its detail is its signature. Neovim applies the
  -- item's edit, and one undo restores the line.
  begin("nvim.completion.local")
  vim.api.nvim_buf_set_lines(words_buf, 7, 7, true, { "\t\tli" })
  typed = vim.api.nvim_buf_get_lines(words_buf, 0, -1, true)
  vim.o.undolevels = vim.o.undolevels
  response, err = client:request_sync("textDocument/completion", {
    textDocument = { uri = words_uri }, position = { line = 7, character = 4 },
  }, 20000, words_buf)
  assert(response and not response.err, "completion failed: " .. vim.inspect(err or response.err))
  list = response.result
  local labels = {}
  for k = 1, 5 do labels[k] = list and list.items[k] and list.items[k].label end
  item = list and list.items[1]
  assert(vim.deep_equal(labels, { "line", "a", "b", "this", "join" }) and list.isIncomplete == false
    and item.kind == vim.lsp.protocol.CompletionItemKind.Variable and item.detail == "var line: int"
    and item.sortText == "0000" and vim.deep_equal(item.textEdit, completion_edit("line", {
      start = { line = 7, character = 2 }, ["end"] = { line = 7, character = 4 },
    })), "unexpected declaration completion: " .. vim.inspect(list and { labels, item }))
  vim.lsp.util.apply_text_edits({ {
    newText = item.textEdit.newText, range = item.textEdit.replace or item.textEdit.range,
  } }, words_buf, client.offset_encoding)
  assert(vim.api.nvim_buf_get_lines(words_buf, 7, 8, true)[1] == "\t\tline",
    "the declaration completion was not applied: " .. vim.inspect(vim.api.nvim_buf_get_lines(words_buf, 7, 8, true)))
  vim.o.undolevels = vim.o.undolevels
  vim.cmd("silent undo")
  assert(vim.deep_equal(vim.api.nvim_buf_get_lines(words_buf, 0, -1, true), typed),
    "undo did not restore the typed prefix")
  vim.api.nvim_buf_set_lines(words_buf, 7, 8, true, {})
  assert(vim.deep_equal(vim.api.nvim_buf_get_lines(words_buf, 0, -1, true), original),
    "the buffer was not restored")
  passed("completion after li ranked line, a, b, this, and join first, line with var line: int; "
    .. "applying it and undo restored the line")

  -- After ".", the members of the receiver's type alone, from an analysis of
  -- the project with the unsaved text, repaired after the ".": the parameter
  -- "a" is a string, whose one member is its length. Neovim applies the
  -- item's edit, which inserts after the ".", and one undo restores the line.
  begin("nvim.completion.member")
  vim.api.nvim_buf_set_lines(words_buf, 7, 7, true, { "\t\ta." })
  typed = vim.api.nvim_buf_get_lines(words_buf, 0, -1, true)
  vim.o.undolevels = vim.o.undolevels
  response, err = client:request_sync("textDocument/completion", {
    textDocument = { uri = words_uri }, position = { line = 7, character = 4 },
    context = { triggerKind = 2, triggerCharacter = "." },
  }, 20000, words_buf)
  assert(response and not response.err, "completion failed: " .. vim.inspect(err or response.err))
  list = response.result
  item = list and list.items[1]
  assert(list and #list.items == 1 and list.isIncomplete == false and item.label == "length"
    and item.kind == vim.lsp.protocol.CompletionItemKind.Field and item.detail == "def length: int"
    and item.sortText == "0000" and vim.deep_equal(item.textEdit, completion_edit("length", {
      start = { line = 7, character = 4 }, ["end"] = { line = 7, character = 4 },
    })), "unexpected member completion: " .. vim.inspect(list))
  vim.lsp.util.apply_text_edits({ {
    newText = item.textEdit.newText, range = item.textEdit.replace or item.textEdit.range,
  } }, words_buf, client.offset_encoding)
  assert(vim.api.nvim_buf_get_lines(words_buf, 7, 8, true)[1] == "\t\ta.length",
    "the member completion was not applied: " .. vim.inspect(vim.api.nvim_buf_get_lines(words_buf, 7, 8, true)))
  vim.o.undolevels = vim.o.undolevels
  vim.cmd("silent undo")
  assert(vim.deep_equal(vim.api.nvim_buf_get_lines(words_buf, 0, -1, true), typed),
    "undo did not restore the typed receiver")
  vim.api.nvim_buf_set_lines(words_buf, 7, 8, true, {})
  assert(vim.deep_equal(vim.api.nvim_buf_get_lines(words_buf, 0, -1, true), original),
    "the buffer was not restored")
  passed("completion after a. returned only the field length, def length: int; applying it and undo restored the line")

  -- Neovim declares dynamic registration of formatting, so the server
  -- registers it for Virgil documents after initialized. vim.lsp.buf.format()
  -- applies its edits to a misindented file, outside the project, which the
  -- test writes and doesn't save.
  begin("nvim.formatting.buffer")
  local format_path = vim.fs.joinpath(root, "format.v3")
  assert(vim.fn.writefile({
    "component Format {",
    "  def run(a: int) -> int {",
    "      if (a > 0) {",
    "    return a;",
    "      }",
    "  var b=a;",
    "  return b;",
    "  }",
    "}",
  }, format_path) == 0, "could not write " .. format_path)
  vim.cmd.edit(vim.fn.fnameescape(format_path))
  local format_buf = vim.api.nvim_get_current_buf()
  wait_for("format.v3 attachment", function() return vim.lsp.buf_is_attached(format_buf, client.id) end)
  wait_for("the formatting registration for format.v3", function()
    return client:supports_method("textDocument/formatting", format_buf)
  end)
  vim.lsp.buf.format({ bufnr = format_buf, timeout_ms = 10000 })
  local formatted = table.concat(vim.api.nvim_buf_get_lines(format_buf, 0, -1, true), "\n")
    .. (vim.bo[format_buf].eol and "\n" or "")
  local expected = table.concat({
    "component Format {",
    "\tdef run(a: int) -> int {",
    "\t\tif (a > 0) {",
    "\t\t\treturn a;",
    "\t\t}",
    "\t\tvar b = a;",
    "\t\treturn b;",
    "\t}",
    "}",
  }, "\n") .. "\n"
  assert(formatted == expected, "unexpected formatted text: " .. vim.inspect(formatted))
  local cli = vim.system({ "virgil-lsp", "format", format_path }):wait(10000)
  assert(cli.code == 0, "virgil-lsp format exited with code " .. cli.code .. ": " .. (cli.stderr or ""))
  assert(formatted == cli.stdout, "buffer differs from virgil-lsp format stdout: " .. vim.inspect(cli.stdout))
  vim.api.nvim_set_current_buf(words_buf)
  print("PASS: nvim.formatting.buffer")
  passed("vim.lsp.buf.format() reindented format.v3 with tabs and spaced its =, matching the CLI byte for byte")

  -- Other JSON files stay with the editor. Project file buffers go to the same
  -- client, so its configuration diagnostics follow unsaved edits. The client
  -- attaches to the project file after the other JSON buffer has been handled.
  begin("nvim.configuration.json-routing")
  vim.cmd.edit(vim.fs.joinpath(root, "package.json"))
  local other_json = vim.api.nvim_get_current_buf()
  vim.cmd.edit(vim.fs.joinpath(root, ".virgil-lsp.json"))
  local config_buf = vim.api.nvim_get_current_buf()
  wait_for("client attachment to the project file", function()
    return vim.lsp.buf_is_attached(config_buf, client.id)
  end)
  assert(#vim.lsp.get_clients({ bufnr = other_json }) == 0, "client attached to package.json")
  passed("the client attached to .virgil-lsp.json, and no client attached to package.json")
  begin("nvim.configuration.unsaved")
  vim.api.nvim_buf_set_lines(config_buf, 1, 1, false, { '  "bogus": 1,' })
  wait_for("UnknownField after an unsaved project file edit", function()
    return codes(latest(config_uri)) == "UnknownField"
  end)
  vim.api.nvim_buf_set_lines(config_buf, 1, 2, false, {})
  wait_for("cleared configuration diagnostics after undoing the edit", function()
    return #latest(config_uri).diagnostics == 0
  end)
  passed('an unsaved "bogus": 1 in .virgil-lsp.json gave UnknownField, which cleared when the line was removed')

  -- The registration's document selector is [{ language = "virgil" }], with
  -- no documentFormattingProvider in the initialize result, so the client
  -- finds no formatter from the server for the project file, a json buffer.
  begin("nvim.formatting.selector")
  assert(client.server_capabilities.documentFormattingProvider == nil,
    "unexpected documentFormattingProvider: " .. vim.inspect(client.server_capabilities.documentFormattingProvider))
  assert(not client:supports_method("textDocument/formatting", config_buf),
    "the client would format .virgil-lsp.json")
  assert(client:supports_method("textDocument/formatting", format_buf), "the client would not format format.v3")
  print("PASS: nvim.formatting.selector")
  passed("no documentFormattingProvider; supports_method(textDocument/formatting) was false for .virgil-lsp.json "
    .. "and true for format.v3")

  -- Graceful stop sends shutdown and exit; do not force-kill the success path.
  begin("nvim.shutdown.clean")
  client:stop()
  wait_for("project server exit", function() return exits[client.id] ~= nil end)
  local exited = exits[client.id]
  assert(exited.code == 0 and exited.signal == 0,
    "server did not exit cleanly: " .. vim.inspect(exited))
  wait_for("client removal", function() return vim.lsp.get_client_by_id(client.id) == nil end)
  print("PASS: Neovim attach, diagnostics publish/clear, symbols, Virgil root, definition, type definition, inlay hints, hover, signature help, references, document highlights, implementation, type and call hierarchy, rename and undo, keyword, declaration, and member completion, formatting, workspace symbols, project file edits, and clean server exit")
  passed("the server exited with code 0 and signal 0, and the client was removed")
end

vim.schedule(function()
  local message
  local ok, err = xpcall(check, function(e)
    message = tostring(e)
    return debug.traceback(e)
  end)
  if not ok then
    -- The check that began last failed. A failure outside a check has no ID,
    -- and run.sh reports it as an issue of the run.
    record({
      id = current or vim.NIL, status = "fail", startedAt = started or now(), endedAt = now(),
      observation = message, reason = message,
      failureCode = message:find("timed out waiting for", 1, true) and "wait-timeout" or "error",
    })
    io.stderr:write("FAIL: Neovim smoke test: " .. err .. "\n")
    if client then
      client:stop(true)
    end
    vim.cmd("cquit 1")
  else
    vim.cmd("qa!")
  end
end)
