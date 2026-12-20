# memory-ledger

[Claude Code](https://code.claude.com) 外掛：把 auto-memory 裡的專案筆記變成可追蹤的帳本。

- **Dashboard**：`memory-ledger generate` 從 `project_*.md` 的 `status`、`observe_until`、`checkpoints`、`chores`、`leftovers` frontmatter 產生 `dashboard.md`，列出哪些逾期、哪些今天到期、哪些在觀察中、進行中或待辦。
- **驗證器**：`memory-ledger validate` 抓出平常沒人發現的問題：無效的 `status`（專案會靜默從 dashboard 消失）、無法解析的查核點日期或沒有縮排的清單項目（永遠不會到期）、失效的 `[[wikilink]]`，以及兩份索引都走不到的 memory 檔。
- **Hook**：PostToolUse hook 會在寫入每個 `project_*.md` 的當下進行驗證。
- **Skills**：`memory-ledger:conventions`（規約，供 Claude 遵守）與 `memory-ledger:due`（每日回查流程，產出 PASS/FAIL/BLOCKED 表）。

純 Python 標準函式庫，沒有任何相依套件。

## 安裝

```text
/plugin marketplace add NeoWYM/memory-ledger
/plugin install memory-ledger@memory-ledger
```

依 Claude Code 外掛文件，外掛啟用期間 `bin/` 目錄會加入 Bash 工具的 PATH，Claude 可直接以 `memory-ledger` 執行。若找不到，或要在自己的 shell 使用，請執行外掛安裝目錄中的腳本。已安裝的外掛會複製到 `~/.claude/plugins/cache/<marketplace>/<plugin>/<version>/`（見 [plugin loading](https://code.claude.com/docs/en/plugins/loading)）；若設定了 `CLAUDE_CODE_PLUGIN_CACHE_DIR`，它會取代 `~/.claude/plugins` 這個根目錄（見[環境變數文件](https://code.claude.com/docs/en/env-vars)）。下列片段會挑選已安裝的最高版本，找不到時印出訊息並以 `exit 1` 結束；在互動式 shell 中請存成腳本或用 `bash -c` 執行，不要直接貼上，以免關閉 terminal：

```bash
root="${CLAUDE_CODE_PLUGIN_CACHE_DIR:-$HOME/.claude/plugins}"
dir=$(for d in "$root"/cache/*/memory-ledger/*/; do
  [ -f "${d}scripts/memory_ledger.py" ] && printf '%s %s\n' "$(basename "$d")" "$d"
done | sort -V -k1,1 | tail -1 | cut -d' ' -f2-)
[ -n "$dir" ] || { echo "memory-ledger plugin not found under $root/cache" >&2; exit 1; }
python3 "${dir}scripts/memory_ledger.py" validate --memory-dir <dir>
```

或把 `bin/memory-ledger` 連結到 PATH 內。

## Frontmatter

欄位放在 project memory 檔的 `metadata:` 底下（與 Claude Code 寫入 memory 檔的方式一致）。清單項目必須縮排。

```yaml
---
name: example-project
description: 顯示在 dashboard 上的一句話
metadata:
  type: project
  status: observing
  observe_until: 2026-12-01
  checkpoints:
    - 2026-11-20 | verify the first scheduled run produced output
  chores:
    - remove the temporary branch
  leftovers:
    - ~/work/tasks/example/
---
```

| 欄位 | 意義 |
| --- | --- |
| `type: project` | 必填，檔案才會被追蹤。 |
| `status` | `todo`、`active`、`observing`、`done` 或 `superseded`。`done` 與 `superseded` 是終態，會離開 dashboard；其他值一律視為驗證錯誤。 |
| `observe_until` | `YYYY-MM-DD`。該專案自己的觀察期，一個專案最多一個；過期後標為逾期。 |
| `checkpoints` | `YYYY-MM-DD \| 要查什麼` 的清單。有日期的子項目，獨立成一個區段，逾期或今日到期會標示。 |
| `chores` | 無日期的收尾事項清單。即使專案已是終態也照樣顯示。 |
| `leftovers` | 專案結案後預期會消失的絕對路徑（或 `~/...`）清單，例如暫存目錄或大型匯出檔 `/srv/data/big-export.csv`。只對 `done` 與 `superseded` 的專案生效：路徑仍存在時，在 chores 區段顯示一行（並計入該區段數量），尾綴「（遺留路徑仍存在）」；路徑消失後該行自動消失。不要列出打算保留的整個目錄。行尾的 YAML 註解（`- ~/work/tmp/  # scratch`）會被忽略。非絕對路徑在任何 status 下都是驗證錯誤，且不會顯示在 dashboard。 |

完整規則與背後的理由見 [`skills/conventions/SKILL.md`](skills/conventions/SKILL.md)（英文）。

## 命令列

```text
memory-ledger generate --memory-dir DIR [--output PATH] [--locale en|zh-TW] [--today YYYY-MM-DD] [尺寸旗標]
memory-ledger validate --memory-dir DIR [尺寸旗標] [FILES...]
memory-ledger agenda [--memory-dir DIR] [--date YYYY-MM-DD] [--json]
memory-ledger hook          # 從 stdin 讀取 PostToolUse JSON
```

- 記憶目錄不會從工作目錄推導。請傳入 `--memory-dir` 或設定 `MEMORY_LEDGER_DIR`；兩者皆無時，`generate` 與 `validate` 會拒絕執行（exit 2）。
- `generate` 預設寫入 `<memory-dir>/dashboard.md`，可用 `--output` 改路徑，發現的問題以警告印出。成功 exit 0，用法或寫入錯誤 exit 2。
- `validate`：乾淨 exit 0，有任何發現 exit 1，用法錯誤（沒有記憶目錄、檔名參數不存在）或內部錯誤 exit 2。帶檔名參數時只檢查那些檔案，並略過索引與尺寸檢查。
- `agenda` 列出以 `--date`（預設為系統日期）產生 dashboard 時會標出的項目，且不寫任何檔案：日期在該日（含）之前的查核點（附 `overdue_days`，當天為 0）、嚴格早於該日的 `observe_until`、所有 `chores` 項目（已結案專案也算），以及已結案專案仍存在的 `leftovers` 路徑。它讀的專案檔與 `generate` 相同、套用相同規則，只回傳原始資料。加 `--json` 時輸出 `{"date": ..., "items": [...]}`；每個項目有 `kind`（`checkpoint`、`observe_until`、`chore` 或 `leftover`）、`file`、`name`、`status`、`date` 與 `overdue_days`（chore 與 leftover 兩者皆為 `null`）以及 `text`（查核點文字、`observe_until` 專案的 description、chore 那一行，或去掉註解的 leftover 路徑），以 UTF-8 輸出、不做跳脫。不加 `--json` 時，同樣的項目以同樣順序輸出為 tab 分隔的行：kind、日期（沒有則 `-`）、逾期天數（沒有則 `-`）、檔名、文字。順序：逾期項目依日期（同日依檔名，再 `observe_until` 先於查核點，再依檔內順序），其次是該日到期的項目，再來是 chores，最後是 leftovers。沒有記憶目錄、目錄不存在或 `--date` 不是真實的 `YYYY-MM-DD` 日期時，exit 2 且 stdout 為空。
- `hook` exit 0（沒有要回報的，或任何內部錯誤）或 exit 2（發現的問題寫到 stderr）。
- `--today` 可覆寫日期（測試與可重現輸出用）。

## 尺寸警告

`MEMORY.md` 每個 session 都會載入，它的大小每一輪都在付費；而一直長大的 memory 檔多半是進度流水帳，該濃縮成決策。不帶檔名的 `validate`（以及 `generate`）會量這兩件事，超過上限時在 stderr 印出警告。警告不改變 exit code：最可能超標的正是進行中的檔案，若讓每日檢查紅上好幾週直到它們結案，只會教大家忽略它。

| 旗標 | 環境變數 | 預設 | 量什麼 |
| --- | --- | --- | --- |
| `--index-max-lines` | `MEMORY_LEDGER_INDEX_MAX_LINES` | 120 | `MEMORY.md` 的行數 |
| `--index-max-bytes` | `MEMORY_LEDGER_INDEX_MAX_BYTES` | 24576 | `MEMORY.md` 的位元組數 |
| `--file-max-lines` | `MEMORY_LEDGER_FILE_MAX_LINES` | 100 | `MEMORY.md` 連到的每個檔案的行數 |
| `--file-max-bytes` | `MEMORY_LEDGER_FILE_MAX_BYTES` | 20480 | `MEMORY.md` 連到的每個檔案的位元組數 |

`0` 代表停用；旗標優先於環境變數。只量 `MEMORY.md`（或下節的產生式 `INDEX.md`）連到的檔案：只能從 `archive_index.md` 走到的已結案專案，除非有人刻意打開否則不會被載入，長度沒有成本。Hook 不跑尺寸掃描。

兩個單檔上限各自獨立，同一個檔可能兩邊都被列出。位元組比較能反映讀一個檔的成本：硬換行的小檔會超過行數上限，每行很長的大檔卻永遠不會。只想看位元組就設 `--file-max-lines 0`。

超過上限的檔怎麼處理，要看專案結案了沒。已結案的就濃縮。未結案的通常濃縮不了：過程紀錄裡還夾著之後會用到的識別碼與注意事項。這時改用搬移：

- 把已結束階段的節原文剪到冷檔（例如 `project_x_stage_log.md`），冷檔寫終止的 `status`、不寫 `section`，只從 `archive_index.md` 連。
- 主檔留一小節指路，寫明哪種情境該開冷檔的哪一部分。
- 用機械方式核對：冷檔內文等於被移走的那些行，`validate` 仍然通過。
- 查核點或未滿足的退出條件指到的節不要搬；冷檔不寫查核點。

這樣不刪任何內容，主檔縮到只剩現況。兩個檔合計會比原來大，省的是只需要主檔的那些 session。

## 子索引

永遠不會結案的條目——事故紀錄、參考資料——才是讓 `MEMORY.md` 長大的主因，因為結案搬 archive 的流程只排得掉專案。子索引把一整個目錄收到一行後面：

```text
memory-ledger generate --memory-dir DIR --subindex incident_kb
```

會寫出 `incident_kb/INDEX.md`：該目錄每個 `*.md` 一行，格式 `- [標題](檔名) — 何時打開`。標題依序取 frontmatter 的 `title`、`name`、檔內第一個 `# ` 標題、檔名；提示文字依序取 `open_when`、`description`。兩者都沒有的檔仍會以標題列出，確保走得到。接著把 `MEMORY.md` 裡逐檔的行換成一個 markdown 連結，例如 `- [事故知識庫](incident_kb/INDEX.md) — 診斷前先讀`（純文字提到檔名不算連結）——只有觸發條件是「做 X 之前先看」而非症狀的檔，才保留逐檔的行。

- 每次 `generate` 都會重新整理由 memory-ledger 產生的 `INDEX.md`（靠完整的 banner 行辨識）；`--subindex` 只在第一次建立時需要（可重複指定，必須是記憶目錄的子目錄，名稱只能用字母、數字、`_`、`-`、`/`）。帶 `--output`（預覽寫到別處）時既有的不會重整，只寫 `--subindex` 明確指定的目錄。手寫的同名 `INDEX.md` 不會被碰，`--subindex` 也會拒絕覆蓋它；它被當成一般 memory 檔處理（需要索引行、wikilink 會被檢查），與 0.1.x 相同。
- 產生式 `INDEX.md` 列出的檔案，只有在 `MEMORY.md` 或 `archive_index.md` 有連到該 `INDEX.md` 時才算已索引；否則整個目錄都走不到，會被回報。只從 `archive_index.md` 連到的目錄視為已結案：走得到，但尺寸掃描不量。產生式 `INDEX.md` 本身不需要索引行。檔名含 `)` 的檔案無法列出（markdown 沒有對應的連結寫法），會被回報為走不到。
- 當產生式 `INDEX.md` 與目錄內容不一致（例如新增檔案或改了 `description`），`validate` 與 `generate` 會警告但不失敗；只比對條目行，換語系重新產生不算過時。新檔在重新產生之前也會被回報為走不到。

## 語系

dashboard 的文字由 `--locale` 或 `MEMORY_LEDGER_LOCALE` 決定，可用值為 `en`（預設）與 `zh-TW`（台灣繁體中文）。多數驗證器訊息兩種語系皆為英文，有三處會本地化：零縮排清單項目的訊息、「查核點格式錯誤」訊息中的佔位文字，以及 hook 提示。若有工具依標題文字讀取 dashboard，請固定語系；各區段標題前的 emoji 在所有語系都相同。

## Hook 行為

`hooks/hooks.json` 為 `Write|Edit|MultiEdit` 註冊 PostToolUse hook。外掛的 hook 會在每個專案觸發，因此刻意保守：

- 只有當 `tool_input.file_path` 符合 `*/memory/project_*.md`，且該檔 frontmatter 為 `type: project` 才動作，記憶目錄就是該檔的上層目錄；其他檔案（例如無關的 `memory/` 資料夾裡的筆記）一律忽略。
- 只驗證被改的那一個檔（status、checkpoints、leftovers、清單縮排、wikilink），不會因為別的檔有舊問題而打斷不相關的編輯。
- 有發現時以 exit 2 將內容寫到 stderr（Claude 看得到）；否則 exit 0 且無任何輸出，輸入格式錯誤或缺欄位時也一樣。
- 選用的執行紀錄：把 `MEMORY_LEDGER_HOOK_LOG` 設為絕對路徑或 `~/` 開頭的路徑，hook 每驗證一個檔案就追加一行 JSON，例如 `{"ts": "2026-12-18T09:30:00.123456+08:00", "file": "/path/to/memory/project_x.md", "result": "fail", "findings": 2}`。`findings` 是 hook 印到 stderr 的發現行數，不含提示行（一個不合法的 `status` 算 2 行：標題與明細）。被跳過的輸入不寫；未設或為空字串不會建立檔案；展開 `~` 後仍是相對路徑時一律不寫（不提示）；不會自動建立上層目錄；寫入失敗一律忽略，不會改變 exit code 或 stderr。每次呼叫都各自以 append 開關檔，所以用 rename 方式輪替（logrotate 不需 `copytruncate`）是安全的。

## 套用到既有的記憶目錄

1. 執行 `memory-ledger validate --memory-dir <dir>` 並閱讀結果。舊檔通常需要補 `status`（已完成的用 `done`），以及在 `MEMORY.md` 或 `archive_index.md` 補上連結。
2. 在要追蹤的 project 檔補上 `status`（視情況補 `observe_until`、`checkpoints`、`chores`、`leftovers`）。
3. 執行 `memory-ledger generate --memory-dir <dir>`。
4. 把已結案專案的連結從 `MEMORY.md` 搬到 `archive_index.md`，讓常載入的索引維持精簡。驗證器把兩個檔案加上所有產生式 `INDEX.md` 合起來視為「索引」。
5. `MEMORY.md` 還是一直長大時，把常青的目錄收到子索引後面（見上節）。

## 產生式 MEMORY.md

`MEMORY.md` 的索引行會漂移：觸發語寫完一次就沒人動，檔案內容卻一直前進。把觸發語放在檔案自己身上就能解決。在記憶目錄建立 `MEMORY.header.md`，`generate` 就會從它加上每個現行檔案的 frontmatter 寫出 `MEMORY.md`：

```yaml
---
sections:
  - 基礎設施
  - 作業工具
pinned:
  - 基礎設施 | - [事故知識庫](incident_kb/INDEX.md) — 診斷前先讀
---
# Memory Index

> 前言文字，原樣放在最上面。
```

| 欄位（`metadata:` 底下） | 意義 |
| --- | --- |
| `section` | 有它檔案才會出現；必須是 header `sections:` 裡的一個（其他值是驗證錯誤，因為檔案會靜默消失）。 |
| `open_when` | 觸發語：什麼時候該打開這個檔。缺少（且沒有 `group`）時退回 `description` 並警告。 |
| `title` | 連結文字。預設依序取 `name`、第一個 `# ` 標題、檔名。 |
| `group` | 同一 section 與 group 的檔案併成一行：`- [ref] 群組：[a](a.md)（何時）；[b](b.md)`。 |

標籤（`[project]`、`[ref]`、`[feedback]`…）由 `type` 決定；子索引目錄下的檔案依目錄標示（`incident_kb/` → `[incident]`）。終態專案與 `archive_index.md` 連到的檔案永遠不會被渲染，所以結案仍然只是把連結搬到 archive。不屬於任何檔案的行（例如指向產生式 `INDEX.md` 的指標）寫在 `pinned:`，格式 `<section> | - <整行>`。

手動加進 `MEMORY.md` 的行只會活到下一次 `generate`，驗證器會警告索引已過時；要長久加一條，就在檔案上寫 `section`＋`open_when`。`--output` 只預覽 dashboard，不動 `MEMORY.md`。

把既有的手寫索引轉過來：

```text
memory-ledger migrate-index --memory-dir DIR --dry-run   # 計畫：要標的檔案、解析不了的行、要釘住的行、標籤不符
memory-ledger migrate-index --memory-dir DIR             # 寫出 MEMORY.header.md 與各檔欄位；印出成員層級的差異
memory-ledger generate --memory-dir DIR                  # 寫出 MEMORY.md
```

`migrate-index` 認得 `- [label] [title](file) — 觸發語` 與群組行 `- [label] 群組：[a](a.md)（觸發語）；[b](b.md)`（全形與半形標點皆可）。它不覆寫已存在的欄位，也不寫 `MEMORY.md`。只指向索引檔（例如 `incident_kb/INDEX.md`）的行會原樣釘進 header；放不進去的——同一行混了這種指標與一般檔案、連到記憶目錄外、檔案不存在、section 內的說明文字——都會印出來交給你處理，手寫標籤與檔案 `type` 不符時也會列出。含 BOM、frontmatter 沒有結尾、或 `metadata:` 是行內值的檔案會在寫入任何東西之前被拒絕。先備份目錄：它會改每個被索引檔案的 frontmatter。header 沒有 `sections:` 時 `generate` 會拒絕寫 `MEMORY.md`。

## 升級

見 [CHANGELOG.md](CHANGELOG.md)（英文）；每個版本都會寫明既有記憶目錄需不需要調整。0.2.0 不需要：新檢查只是警告，子索引是選用。0.3.0 在你建立 `MEMORY.header.md` 之前也什麼都不改；要採用就用 `migrate-index`。0.4.0 不需要：只多一個單檔位元組警告。0.5.0 不需要：沒有 `leftovers` 欄位、也沒設 `MEMORY_LEDGER_HOOK_LOG` 時輸出與 0.4.0 完全相同；兩者都是選用。0.6.0 不需要：只新增唯讀的 `agenda` 子指令，既有輸出都不變。

## 開發

```text
python3 -m unittest discover -s tests
claude plugin validate .
```

測試使用 `tests/fixtures` 下的合成記憶目錄，以及 `tests/golden` 下的 golden dashboard。

## 限制

- 依賴 Claude Code auto-memory 的檔案格式：以 `---` 開頭的 frontmatter 區塊，且欄位巢狀在 `metadata:` 底下。若該格式改變，解析器可能需要更新。
- frontmatter 解析器刻意做得很小，不是完整的 YAML 解析器。它只讀扁平的 `key: value` 行與清單欄位（`checkpoints`、`chores`、`leftovers`；header 檔另有 `sections`、`pinned`）。它會去掉純量值與清單項目外層成對的引號（雙引號內的 `\"` 與 `\\` 會還原，其他跳脫字元維持原樣；單引號內的 `''` 還原為 `'`），這是 Claude Code 寫入 memory 時可能重新序列化的形式；引號不成對則保持原樣。區塊純量（`|`、`>`）、帶項目的行內清單與多行值不支援；沒有縮排的清單項目會被忽略，因此驗證器會把它回報為問題。
- 索引連結偵測只認 `(name.md)` 形式，名稱限英數字、底線、連字號與斜線。
- Hook 只看得到 Write、Edit、MultiEdit 工具的編輯，看不到透過 shell 指令做的修改。
- 缺少 `type: project` frontmatter 的 `project_*.md` 檔，dashboard 與所有逐檔檢查都看不到它。不帶檔名的 `validate` 與重新產生時的警告會列出這類檔案；hook 則直接忽略。
- `checkpoints`、`chores` 與 `leftovers` 必須是清單。純量值（如 `checkpoints: 2026-10-15 | text`）會被回報為問題，因為解析器會忽略它；沒有項目請寫 `[]`。
- Hook 先寫 `MEMORY_LEDGER_HOOK_LOG` 的紀錄行、再把發現輸出到 stderr，所以 log 路徑若指向會阻塞的位置（FIFO、卡住的網路檔案系統）會拖住 hook；請指向本機的一般檔案。內部檢查發生錯誤而被吞掉時，log 仍會記為 `pass`。

## 授權

MIT，見 [LICENSE](LICENSE)。

[English README](README.md)
