-- LazyVim plugin spec for the Virgil language server.
-- Copy to ~/.config/nvim/lua/plugins/virgil.lua
vim.filetype.add({ extension = { v3 = "virgil" } })

-- Virgil sources indent with tabs. LazyVim turns on expandtab, which would
-- indent new lines with spaces; the VS Code extension sets
-- editor.insertSpaces to false for the same reason.
vim.api.nvim_create_autocmd("FileType", {
  pattern = "virgil",
  group = vim.api.nvim_create_augroup("virgil_lsp_indent", { clear = true }),
  callback = function(args) vim.bo[args.buf].expandtab = false end,
})

-- Neovim asks for inlay hints after every change while they are on, and each
-- request makes the server analyze the program again, which the next key
-- makes stale. So Virgil buffers hide their hints in Insert mode and show
-- them again in Normal mode. Hints that were already off stay off. To keep
-- hints in Insert mode, delete this block through the ModeChanged autocommand.
local paused_hints = {}
local hints_group = vim.api.nvim_create_augroup("virgil_lsp_insert_hints", { clear = true })

local function pause_hints(buf)
  if vim.api.nvim_buf_is_loaded(buf) and vim.bo[buf].filetype == "virgil"
    and vim.lsp.inlay_hint.is_enabled({ bufnr = buf }) then
    paused_hints[buf] = true
    vim.lsp.inlay_hint.enable(false, { bufnr = buf })
  end
end

local function pause_during_insert(buf)
  local mode = vim.api.nvim_get_mode().mode
  if mode:match("^[iR]") or mode:match("^ni") then pause_hints(buf) end
end

vim.api.nvim_create_autocmd("InsertEnter", {
  group = hints_group,
  callback = function(args) pause_hints(args.buf) end,
})
vim.api.nvim_create_autocmd("BufEnter", {
  group = hints_group,
  callback = function(args) pause_during_insert(args.buf) end,
})
vim.api.nvim_create_autocmd("LspAttach", {
  group = hints_group,
  callback = function(args)
    -- Wait until Snacks' scheduled callback has enabled LazyVim's hints.
    vim.schedule(function()
      vim.schedule(function() pause_during_insert(args.buf) end)
    end)
  end,
})
vim.api.nvim_create_autocmd("ModeChanged", {
  group = hints_group,
  pattern = { "*:n", "*:nt" },
  callback = function()
    vim.schedule(function()
      local mode = vim.api.nvim_get_mode().mode
      if mode ~= "n" and mode ~= "nt" then return end
      for buf in pairs(paused_hints) do
        paused_hints[buf] = nil
        if vim.api.nvim_buf_is_loaded(buf) then vim.lsp.inlay_hint.enable(true, { bufnr = buf }) end
      end
    end)
  end,
})

local root_markers = { ".virgil-lsp.json", "DEPS", ".git" }

return {
  {
    "neovim/nvim-lspconfig",
    opts = {
      servers = {
        virgil_lsp = {
          -- virgil-lsp is not in mason; install it yourself and put it on PATH.
          mason = false,
          cmd = { "virgil-lsp", "--stdio" },
          filetypes = { "virgil", "json" },
          -- Of the JSON files, only project files go to the server, so that it
          -- sees their unsaved edits.
          root_dir = function(bufnr, on_dir)
            if vim.bo[bufnr].filetype == "json"
              and vim.fs.basename(vim.api.nvim_buf_get_name(bufnr)) ~= ".virgil-lsp.json" then
              return
            end
            on_dir(vim.fs.root(bufnr, root_markers))
          end,
          -- The Virgil checkout that project files' virgilDependencies are
          -- relative to.
          init_options = { virgilRoot = vim.env.VIRGIL_LOC },
          -- Rename replies with versioned documentChanges, which Neovim
          -- applies but does not declare; the server refuses to rename for a
          -- client without them.
          capabilities = { workspace = { workspaceEdit = { documentChanges = true } } },
        },
      },
    },
  },
}
