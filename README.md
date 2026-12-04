# 社区暗房分区曝光服务

晚班值班师从学员带来的试条读数核定曝光方案。学员用固定遮片在灯台逐闪，显影员凭原纸和实际剂量签收。灯台与配方台分别使用 SQLite，支持断开配方台后在灯台就地继续已获准的曝光。

## 运行

需要 Python 3.11 标准库。运行完整业务回归和样例演示。

```sh
python3 -B check_project.py
python3 -B demo.py
```

演示在临时目录建立两个库，通过实际 HTTP 办理核定、装纸、改方、曝光和交件，然后重开原库复领签件。也可在两个终端用同一组文件重复开班。试用纸的旧库接替流程见 RECOVERY.md。

```sh
python3 -B -m lamp.service --db lamp.sqlite --port 8766 --station-id main --controller http://127.0.0.1:8767
python3 -B -m recipes.service --db desk.sqlite --port 8765 --lamp http://127.0.0.1:8766
python3 -B controller_fixture.py --db controller.sqlite --port 8767
```

`--station-id` 标识执行台（主台与替补台号不同），`--controller` 指向合成灯控器的环回地址；两者均为试用纸所需，普通纸可不配 `--controller`。

接口均使用本机 HTTP POST 和 JSON 对象，配方台默认端口 8765，灯台默认端口 8766。`samples/late-shift.json` 和 `samples/second-batch.json` 可直接提交给配方台 `/proof`。例如在仓库根目录执行以下三次请求。

```sh
curl -sS -H 'Content-Type: application/json' --data-binary @samples/late-shift.json http://127.0.0.1:8765/proof
curl -sS -H 'Content-Type: application/json' -d '{"batch_id":"late-shift"}' http://127.0.0.1:8765/freeze
curl -sS -H 'Content-Type: application/json' -d '{"paper_id":"P","face":"front","load_ref":"tray-P","recipe_id":"frozen:late-shift"}' http://127.0.0.1:8765/issue
```

## 晚班工作流程

1. 值班师从本班试条登记 `zero` 和左右所选刻度，以及带名字的遮片增量。左、右读数必须都有值。刻度是整数，目标是各区刻度减去共同零位所得的非负整数格差。空值退回，实测零按零处理。
2. 系统只核定能由本批遮片从零精确做到的目标。遮片可重复使用，每次至少增加一区。样例全幅 `full` 每次加 `[1,1]`，左闪 `left` 每次加 `[1,0]`。试条目标 `[3,2]` 可由一左两全幅完成。
3. 值班师按校样批冻方，学员凭冻方号和实际装入记录领纸。初装两端确认后完成。确认失答时按原参数续办同一任次，已经完成领用的原纸禁止重复领用。
4. 学员按纸件身份、配方及遮片逐闪。灯台把每次实闪增量逐项相加。只有在候选剂量仍能用核准遮片恰达目标时才会实际曝光。零余量已经达标，任何负余量无解。
5. 值班师可提交在途改方。灯台按它实际受理的顺序和当时剂量决断。旧左闪已经做完时，将原目标 `[3,2]` 改成 `[2,2]` 会留下无解余量 `[1,2]`，因此拒绝并保留原方。若改方先成立，尚未实闪的旧指令失效。
6. 回包失答时，配方台先保留待核，按原号查实正式结局后才发成功首执。灯台可独立按本机配方执行合规本地闪。查单同时给出最新已查实进度和原改方的固定结局，两者可有不同剂量。
7. 显影员持原纸签交，核实装纸任次、正式配方和实际闪次。两区恰达目标才会签交，纸件状态及显影件在同一个配方台事务内提交。
8. 下一班按显影件号复领原件。签件固定签交时的配方、校样出处、实际剂量和全过程闪记，各闪保留其当时生效的配方。重复开班保留已写入的业务数据。

## 配方台接口

| 路径 | 请求 | 结果 |
| --- | --- | --- |
| `/proof` | `batch_id`、`zero`、`readings`（`left`、`right`）、`masks`（`name`、`increment`） | `qualified`、目标、原读数和带出处的遮片。接受原参复交，已核定批次的输入固定。退回批次可校正后再报。 |
| `/freeze` | `batch_id` | 该核定批的冻方号、目标和遮片快照。按批次重取为同一配方。 |
| `/issue` | `recipe_id`、`paper_id`、`face`（`front` 或 `back`）、`load_ref`，试用纸可附非空 `controller_id` | `mounted` 或 `mount_pending`，随附原配方和 `mount`；试用纸回包带同一 `controller_id`。 |
| `/amend` | `paper_id`、`operation_id`、`target` 两格数组 | `pending`、`accepted` 或 `rejected`，携原请求值、已查实 `outcome` 和成功 `receipt`。同一纸同一时刻只有一个在办改方。 |
| `/status` | `paper_id`，可加改方 `operation_id` | 纸件状态、正式 `recipe`、`verified_dose`、`verified_sequence`、改方原结果和已签件号。省略原号时显示最近一次改方。查询会尝试查实在办改方。 |
| `/develop` | `mount`、`handoff_id` | `signed` 清单及固定首执。未签交时可在补足剂量或核实改方后续办。已签同号同参复领。试用纸须先确认灯控器封止且持有连续实闪，签件另带 `controller_id`、`takeover_id`、`closed_sequence`。 |
| `/artifact` | `artifact_id` | 已签原件，含首执、实际闪次、剂量及正式配方。 |

`mount` 由 `/issue` 发出，包含 `paper_id`、`mount_id` 和 `face`，后续按返回的对象提交。`recipe` 含 `recipe_id`、`batch_id`、`target`、`masks`、`previous_recipe_id`。成功改方保持原校样与遮片快照，并引用先前的配方号。

## 灯台接口

| 路径 | 请求 | 结果 |
| --- | --- | --- |
| `/flash` | `mount`、`recipe_id`、`operation_id`、`mask` | `flashed` 携实闪号、序号、增量和当时累计，或 `rejected` 携理由。 |
| `/local-flash` | `mount`、`operation_id`、`mask` | 从灯台本机有效配方就地办理，结果同 `/flash`。 |
| `/snapshot` | `paper_id` | 该纸有效配方、任次、实际剂量、闪次序列。 |
| `/outcome` | `kind`（`amend` 或 `flash`）、`operation_id` | 查得原正式结局时返回 `outcome` 对象，未知时为 `null`。 |

`/mount` 和 `/activate` 由配方台组织调用。闪令与改方各有自己的原号空间。同类原号的已记录结果可按原参复领。同号异参返回 HTTP 409。错误 JSON、缺测和格式错误返回 400，未知档案返回 404，不可达校样目标返回 422，按需读取的服务不可用时返回 503。HTTP 业务错误包含 `error`。闪令和改方的正式业务状态通过响应中的 `state` 和结局字段区分。待核改方的 `outcome` 和 `receipt` 为 `null`。原号查询可以把待核结清，重投同一改方可以在送达前失答后续办。已完成交件结束新改方资格。

## 试用纸的旧库接替

绑定灯控器的试用纸走独立的接替与续闪流程：领纸时附 `controller_id`，替补台从旧库备份开机后调 `/takeover` 接替一次，闪令以灯控器的实闪记录为准，显影前须先封止。接口字段、状态码和现场例子以 RECOVERY.md 为准，其要点如下。

| 灯台路径 | 请求 | 结果 |
| --- | --- | --- |
| `/takeover` | `mount`、`controller_id`、`takeover_id` | `state: taken_over`，含执行台 `station_id` 与接替成立时已出光的 `at_sequence`。同号同参重投取固定回包；另号二次接替、串灯控器或封止后接替冲突。 |
| `/seal` | `mount` | 灯控器封止回包，含 `controller_id`、`takeover_id`（未接替为 `null`）、`closed_sequence`、连续实闪及各闪实际 `station_id`。证据暂缺报 202。 |
| `/flash`、`/local-flash` | 沿用原字段 | 试用纸回包另带 `controller_id` 和实际出光的 `station_id`；备妥未出光截点存在时其他新闪报 202，被接替台的非备妥新闪报 409。 |
| `/outcome` | `mount`、`kind: flash`、`operation_id`，或 `kind: takeover` 填接替号 | 已固定的闪令或接替回包；备妥未结闪令报 202，未知号报 404。查号不准备、不出光、不接替。 |

试用纸不办 `/amend`，灯台也不受理该任次的 `/activate`；原纸面、冻方和遮片持续有效。两台对同一笔已做闪令的同参复领回同一份原执，同一笔只实闪一次。普通纸及旧签件的响应、状态码和读回规则不变。

服务只用合成遮片和整数格计量。确定性回归通过本机 HTTP 逐个控制送达顺序，实际重开原 SQLite 文件，使用手算剂量和正式签件断言业务结果。
