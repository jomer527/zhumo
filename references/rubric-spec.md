# rubric 字段全集

一份 rubric 就是一个学科的「判分标准」。写对了，判分核自动能用；
写错了，`grader.py check` 会拦住。**开批前一定先跑 check。**

---

## 一、顶层字段（两种驱动共用）

| 字段 | 必填 | 说明 |
|---|---|---|
| `schema` | ✓ | 固定 `"zhumo/1"` |
| `id` | ✓ | 唯一标识，如 `bio-r20`、`en-essay-25` |
| `subject` | ✓ | `biology` / `english` / `chinese` / `chemistry` / `physics` / `geography` |
| `topicNum` | ✓ | 题号，如 `"20,1"`。**换题必改**，否则会按旧标准批完整批 |
| `title` | | 人读的标题 |
| `driver` | ✓ | `rule`（逐空）或 `audit`（整体定档） |
| `total` | ✓ | 满分。rule 下必须等于各空之和；audit 下必须等于最高档上限 |
| `grade` | | `高中` |
| `rulePolicy` | | 口径说明，纯人读 |

---

## 二、rule 驱动：`blanks[]`

### 公共字段

| 字段 | 说明 |
|---|---|
| `id` | 空号，字符串。必须与 `tags` 的键一致 |
| `label` | 人读标签。**宽松空请在 label 里写明「（宽松处理）」**，便于体检时肉眼核对 |
| `max` | 本空满分 |
| `type` | 见下六种 |
| `mode` | `strict`（默认，可省）或 `loose` |
| `note` | 判分依据备注，进报告 |

### 八种类型

前六种够用于生物、物理、地理这类「一空一判」的填空；
后两种是化学逼出来的——化学的判分是**有序的**，而且有精度敏感的空。

#### 1. `must_phrase` —— 必须含核心术语

```json
{"id":"2","max":2,"type":"must_phrase","phrase":"种间竞争",
 "alias":["种间竞争关系"],
 "near_miss":["竞争","竞争关系","种间静","捕食"],
 "misread_like":["种间竟争"]}
```

| 字段 | 作用 |
|---|---|
| `phrase` | 核心术语，唯一必须项 |
| `alias` | 等价写法，**必须完整包含核心术语** |
| `near_miss` | 擦边/近义/明确错答。严格→0 分；宽松→满分 |
| `misread_like` | 疑似把字看错了。严格→0 分 + 需回图；宽松→0 分 + 交人 |

> **顺序陷阱**：`near_miss` 与 `misread_like` 有包含关系时，引擎先判 `misread_like`。
> 例：「初次生」含「次生」，若先判 near 就被归成普通错答，丢掉「可能看错字」的线索。

#### 2. `any_of` —— 多组同义表述，命中任一组即满分

```json
{"id":"4","max":2,"type":"any_of","mode":"loose",
 "points":[["最初生物量为0","起初生物量为0"],
           ["最开始没有生物","最初没有生物"]],
 "reject":["土壤条件保留","无人干预"]}
```

`points` 是二维数组：**外层是组**（组间任选其一），**内层是同义写法**（组内任选其一）。
`reject` 是典型错误理由，命中即 0 分且不再交人。

#### 3. `all_of` —— 要素必须齐全

```json
{"id":"3","max":2,"type":"all_of",
 "points":["半滴","无色",["浅红","粉红"],"半分钟"],
 "reject":["紫"]}
```

`points` 里每一项是一个采分点，全部命中才给分。**某一项写成数组时表示「任一命中」**
（`["浅红","粉红"]` 是同一个采分点的两种写法，不是两个条件）。

`reject` 是硬否决：出现即 0 分，判定在 `points` 之前。
化学滴定终点用它——写「紫」说明把 KMnO₄ 过量的颜色当成了终点色，方向说反了。

#### 4. `exact_text` —— 精度敏感的精确匹配

```json
{"id":"1","max":2,"type":"exact_text","accept":["1.2600"],"decimals":4}
```

逐字符匹配。**不能用 `numeric`**：`float("1.2600") == float("1.26")` 为真，
末位 0 会被抹掉，然后判对。

`decimals` 给出期望的小数位数。不中时会单独检查「是不是少了末位 0」，
给出「写 1.26，应 1.2600（4 位小数）」这种能直接告诉学生错在哪的说明。

#### 5. `ordered` —— 有序短路判定

```json
{"id":"4","max":2,"type":"ordered",
 "full_answer":"2MnO4- + 5H2C2O4 + 6H+ = 2Mn2+ + 10CO2 + 8H2O",
 "steps":[
   {"id":"S1","require_any":["="],"reject_any":["⇌","→","≒"],
    "fail_score":0,"why":"必须用等号"},
   {"id":"S2","require_all":["H2C2O4"],"fail_score":0,"why":"草酸不能拆写"},
   {"id":"S3","require_all":["MnO4","H2C2O4","H+","Mn2+","CO2","H2O"],
    "fail_score":0,"why":"6 种物质不全"},
   {"id":"S4","balance":true,"pass_score":2,"fail_score":1,"why":"配平"}
 ]}
```

按 `steps` 顺序逐条判，**靠前的不通过直接返回 `fail_score`，不再往下判**。
这是化学最核心的语义：用 `→` 代 `=` 的卷子即使配平全对也 0 分。

每步支持四个键：

| 键 | 语义 |
|---|---|
| `reject_any` | 出现任一即失败（最高优先级） |
| `require_all` | 必须全部出现 |
| `require_any` | 至少出现一个 |
| `balance` | 调 `chembal` 验配平：`ok`→`pass_score`，`bad`→`fail_score`，`unknown`→`fail_score` + `low` |

`full_answer` 是给自测反推用的，**必须写**，否则「全对」用例覆盖不到配平这一步。

`balance` 走原始文本而非 `norm()` 结果——NFKC 会把 `Fe³⁺` 压成 `Fe3+`，
电荷与下标就分不出来了。详见 `references/subject_chemistry.md` 第四节。

#### 6. `numeric` —— 数值

```json
{"id":"5","max":2,"type":"numeric","value":1200,"tol":0,
 "strip":["个","株","只","条"]}
```

`strip` 是去掉的单位。`tol` 是容差（0 表示必须精确相等）。

#### 7. `combo` —— 多选组合

```json
{"id":"6","max":2,"type":"combo","correct":["A","B"],"full":2,"partial":1}
```

全对 `full`；真子集 `partial`；含错项或空 0 分。顺序无关（`BA` = `AB`）。

#### 8. `manual` —— 强制交人

无法枚举的答案（画图、开放设计）。永远返回 `conf=low`，进「待人工定分」。

#### 9. `model_image` —— 必须看原图判

```json
{"id":"6","max":2,"type":"model_image","label":"X 的两种结构简式",
 "note":"两个甲基须同时在 2,6 或同时在 3,5，硝基与羧基对位"}
```

用于**规则判不了、但模型能判**的空：手绘结构式、合成路线补充、作图题。
引擎返回 0 分 + `need_image`，不进「待人工定分」，进「需回图」。

和 `manual` 的区别是能力边界，不是谨慎程度：

| | 谁判 | 为什么 |
|---|---|---|
| `manual` | 只能人 | 机器没有这个能力（开放设计、主观表述） |
| `model_image` | 模型看原图 | 机器有能力，但**文本转录会丢信息** |

**为什么必须单独一个类型：** 结构式的对错取决于取代基在环上的相对位置。
整行转录只能得到「苯环上有 COOH、NO₂ 和两个 CH₃」，而决定对错的是
「两个甲基在 2,6 还是 3,5」——这句话里没有。拿着它判分只能是猜，
而且猜出来的中间值（半分）看起来最像对的。

判这类空的流程是：`need_image` → 切原图放大 → 逐个顶点确认 → `put` 覆盖。
细节见 `references/subject_chemistry.md` 第五节。

**引擎不给它造「全对」用例**：`selftest` 对这类空只测「有作答/空白都要进
`need_image`」，不测分数——分数本来就不该由引擎给。

### `transcript` —— 这一空要什么样的转录

`model_image` 空建议都声明，`structcheck.py` 照它校验（不声明按 `text` 处理）：

```json
{"id":"6","max":2,"type":"model_image",
 "transcript":{"mode":"structure","require_count":2,
               "require_pos":true,"min_subs":2}}
```

| 字段 | 说明 |
|---|---|
| `mode` | `structure`（取代基-位置表）/ `path`（合成路线 `/` 方程式链）/ `text`（整段文本） |
| `require_count` | 要写几个结构。`2` 对应「写出两种」，少一个就报错 |
| `require_pos` | 要不要 `pos`。**结构式必须 `true`**——位置是判分依据 |
| `min_subs` | 取代基至少几个，少了说明没记全 |

`pos` 是母体顶点编号（苯环 1~6），判分靠它算「邻/间/对位」和「2,6 还是 3,5」。

**结构类空的两个附加字段（记法口径）：**

| 字段 | 值 | 作用 |
|---|---|---|
| `accept_form` | `["键线式","化学式","分子式"]` | 合法的记法，默认三种都认 |
| `reject_form` | `["mixed"]` | `mixed` = 键线式与化学式混写，直接 0 |

判分顺序是**先认记法、再认内容**：整块记法不统一（骨架上又标 CH₃、结构简式夹折线），
内容对不对都不看。细则见 `references/subject_chemistry.md` 第五节之前。

### `selftest_cases` —— 新类型的边界用例

```json
"selftest_cases":[
  {"name":"紫字否决","answer":"...由紫色变为无色...","want":0},
  {"name":"配平错","answer":"...12CO2...","want":1}
]
```

引擎不会猜「什么算错」——化学的「用箭头代等号」「草酸拆写」该判几分，
只有老师知道。所以新类型的边界用例由 rubric 自带，`selftest` 自动跑。

**每一条都应是一个真实的判分分歧**，不是凑数。写不出用例说明这条规则还没想清楚。

### 口径语义表（全科通用）

| 情形 | strict（默认） | loose（须标注） |
|---|---|---|
| 命中 `phrase`/`alias` | 满分 | 满分 |
| 命中 `near_miss` | 0 分，**不交人** | 满分 |
| 命中 `misread_like` | 0 分，**标记回图** | 0 分，**交人定分** |
| 都不命中 | 0 分，**不交人** | 0 分，**交人定分** |
| 空白 | 0 分 | 0 分 |

**严格空永不进「待人工定分」。** 这是「术语是严格定义」这句话在代码里的样子。

---

## 三、audit 驱动：`bands[]` + `hard_rules[]`

### `bands[]` —— 档次表

```json
{"label":"第五档","min":21,"max":25,"desc":"完全完成，覆盖所有要点…"}
```

从低到高排列，必须**首尾相接无空隙**（`check` 会验）。
最高档 `max` 必须等于 `total`。

### `hard_rules[]` —— 体检项

每条必带 `why`（人读理由，会进报告）。可带 `deduct`（硬扣分）或 `ceiling`（定档上限）。

| type | 参数 | 产出 |
|---|---|---|
| `word_count` | `min`,`max`,`deduct` | 越界硬扣分 |
| `paragraphs` | `min`,`deduct`,`ceiling` | 段数不足 → 上限 |
| `keywords` | `points[][]`,`min_hit`,`deduct`,`ceiling` | 要点覆盖不足 → 上限 |
| `connectives` | `list[]`,`min`,`deduct`,`ceiling` | 衔接过少 → 上限 |
| `typos` | `map{wrong:right}`,`per`,`cap` | 拼写疑似 → 扣分 |
| `sentence_len` | `min_avg`,`max_avg` | 只告警，不扣分 |
| `punct` | `deduct` | 段末缺标点 → 扣分 |

#### `keywords` 支持正则

写成 `/…/ ` 的按正则匹配，否则按子串：

```json
["/next (mon|tues|wednes|thurs|fri|satur|sun)day/", "next week", "at 3"]
```

**为什么需要**：日期、人数、地点写不完。「next Friday」「last Sunday」「the 25th of June」
列不尽，一条正则就覆盖了。

#### `ceiling` 的语义

`ceiling` 是**档次名**，不是分数。触发后：

```
分数上限 = min(各条 ceiling 对应档的上限)
```

模型给分超过上限 → `suite.py gate` 判 `CONFLICT`，不放行。

**注意**：`ceiling` 只说「不许更高」，不说「应该多少」。这是 audit 驱动的底线。

### 文体预处理（已内置）

英语应用文的称呼（`Dear Chris,`）与署名（`Yours, Li Hua`）在数段落、查标点时会自动剥掉。
不剥的后果：一封标准三段信被数成五段，「Yours,」被判成句末缺标点。

---

## 四、常见错配

| 症状 | 原因 | 修法 |
|---|---|---|
| `check` 报「满分合计 ≠ total」 | 漏算某空或写错 max | 改 max 或 total |
| 擦边写法被判满分 | 该空误标 `loose` | 删掉 `mode`（默认即严格） |
| 待复核清单永远是空的 | 该空的笔误写进了 `near_miss` 而非 `misread_like` | 移到 `misread_like` |
| 作文体检报「未知体检项」 | `type` 拼错 | 对照第三节表 |
| `ceiling` 不生效 | 写成了分数（`"ceiling":20`） | 改成档次名（`"ceiling":"第四档"`） |
| 换题后整批分数异常 | `topicNum` 没改 | 改 `topicNum`，并 `init` 新工作目录 |
| 入账报 sha256 不符 | 批到一半改了 rubric | **新建工作目录**，别把两套口径混进一本账 |

---

## 五、写一份新 rubric 的最小步骤

1. 抄一份同驱动的现成 rubric（`bio_r20.json` 或 `english_essay_25.json`）
2. 改 `id` / `subject` / `topicNum` / `total` / `title`
3. 按题目的空逐一写 `blanks`（或 `bands` + `hard_rules`）
4. `python scripts/grader.py check <文件>` —— 直到 OK
5. `python scripts/grader.py selftest` —— 从 rubric 反推用例，自动覆盖
6. 拿 **3 份已知答案的卷子**试判，与人工分比对。差 1 分以上就回去看是哪一空

第 6 步不能省。`check` 验的是「标准写得对不对」，验不了「标准写得像不像老师的判断」。
