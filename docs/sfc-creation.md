# 新建多步和嵌套 SFC

将下方 JSON 作为 `spec` 传给 `inspect_new_pro7_project`。检查 `charts` 中的步数、分支深度、连通情况和条件解析结果。副本模式下，用同一份 `spec`、返回的 `plan_sha256` 和新名称调用 `create_pro7_project`。打开新副本后，可用 `get_sfc_chart(name="NestedCycle", limit=500)` 按图元编号逐条核对。完整建工程流程见[从空目录新建工程](new-projects.md)。

## 选择内并行和并行内选择

图中的 `BOOL` 变量只用于离线核对。初始步 `Idle` 选择左右两路。左路的取放和记录同时开始，等 `PlaceLeft` 和 `TraceLeft` 都到达后，由命名转移 `IsReady` 统一决定能否进入 `FinishLeft`。左右两路汇合到 `WaitReady`，再同时启动检测和搬运。检测内部还有一次选择。

```json
{
  "charts": [{
    "name": "NestedCycle",
    "variables": [
      {"name": "LeftBranch", "type": "BOOL"},
      {"name": "RightBranch", "type": "BOOL"},
      {"name": "Done", "type": "BOOL"},
      {"name": "AllReady", "type": "BOOL"}
    ],
    "actions": {"SetDone": "Done := TRUE;"},
    "transitions": {"IsReady": "IsReady := AllReady;"},
    "steps": [
      {"name": "Idle", "choices": [
        {"when": "LeftBranch", "steps": [
          {"name": "LoadLeft", "condition": "Done"},
          {"parallel": [
            {"steps": [
              {"name": "PickLeft", "condition": "Done"},
              {"name": "PlaceLeft"}
            ]},
            {"name": "TraceLeft"}
          ], "condition": "IsReady"},
          {"name": "FinishLeft", "condition": "Done"}
        ]},
        {"when": "RightBranch", "steps": [
          {"name": "LoadRight", "condition": "Done"},
          {"name": "FinishRight", "condition": "AllReady"}
        ]}
      ]},
      {"name": "WaitReady", "condition": "AllReady"},
      {"parallel": [
        {"steps": [
          {"name": "InspectPart", "choices": [
            {"when": "LeftBranch", "name": "TestLeft", "condition": "Done"},
            {"when": "RightBranch", "name": "TestRight", "condition": "AllReady"}
          ]},
          {"name": "RecordPart"}
        ]},
        {"steps": [
          {"name": "PickPart", "actions": ["SetDone"], "condition": "Done"},
          {"name": "DropPart"}
        ]}
      ], "condition": "Done"},
      {"name": "FinishStep", "condition": "AllReady"}
    ]
  }]
}
```

该图有 16 个具名步、2 个选择组、2 个并行组，分支最深 2 层。16 条转移均应有前后步且能解析条件。图元共 58 个，含起点、终步、分支和汇合图元。

| 查看的转移 | 前步 | 后步 |
| --- | --- | --- |
| 左路的 `Done` | `LoadLeft` | `PickLeft`、`TraceLeft` |
| 命名转移 `IsReady` | `PlaceLeft`、`TraceLeft` | `FinishLeft` |
| 主序列的 `AllReady` | `WaitReady` | `InspectPart`、`PickPart` |
| 两路完成后的 `Done` | `RecordPart`、`DropPart` | `FinishStep` |

## 分支的写法

- 主序列首行是初始步。普通步可带 `actions`，出口写 `condition` 或 `choices`。步名在全图内唯一，按大小写不敏感比较。
- `choices` 每路的 `when` 是入口转移，列表顺序决定优先级。一路只有一个步时可以直接写 `name` 和 `condition`。多步写成 `{"when":"LeftBranch","steps":[…]}`，路内最后一步也有出口转移。
- `parallel` 的所有支路同时开始。每路可用 `{"name":"TraceLeft"}` 或 `{"steps":[…]}`。路内的末步只写步名和可选动作，统一的 `condition` 放在整组上。各路可以有不同数量的步。
- 主序列、并行支路都以具名步开始。选择支路已有 `when` 入口转移，可以直接接并行组。要在并行支路内嵌套选择或并行，应保留该支路自己的末步。
- 每组 2 至 12 路。全图最多 128 个阶段和 500 个图元。`stages` 按各层的具名步和并行组计数，单步简写也算一步。`steps` 只计具名步。每个具名步最多关联 64 个已定义的动作。
- `condition` 和 `when` 支持可解析的 BOOL、位地址、布尔常量或 `transitions` 中的正文名称。复杂表达式请用命名转移。动作和转移正文可以是 ST 字符串，或含 `language` 和 `code` 的对象。LD/FBD 需提供完整图形正文。

## 条件回跳

用 `label` 给目标步加标签。选择组的 `jump` 引用这个标签。下例中，`Ready` 使初始步进入 `Working`。若 `Retry` 成立，回到标为 `Again` 的 `Working`。若 `Retry` 不成立而 `Done` 成立，顺序进入终步。两个条件都不成立时，保持在 `Working`。

```json
{
  "charts": [{
    "name": "ReturnCycle",
    "variables": [
      {"name": "Ready", "type": "BOOL"},
      {"name": "Done", "type": "BOOL"},
      {"name": "Retry", "type": "BOOL"}
    ],
    "steps": [
      {"name": "Idle", "condition": "Ready"},
      {"name": "Working", "label": "Again", "choices": [
        {"when": "Retry", "jump": "Again"},
        {"when": "Done", "continue": true}
      ]}
    ]
  }]
}
```

- 标签放在转移后的普通步上，图内唯一。每个标签至少有一个跳转引用。多处跳转可以共用同一标签。
- 回跳选择组保留一条 `continue: true` 支路去往下一阶段或终步。其余支路使用 `jump`。每路都要有 `when`，按数组顺序决定优先级。回跳引用当前 `steps` 里已出现的标签，可回到本步。跨支路跳转、前跳、初始步标签和无终步的图会被拒绝。
- 查询原生图时，`kind="label"` 的 `target` 是目标步编号，`jump_ids` 列出引用它的跳转。`kind="jump"` 通过 `label_id` 指向标签，`target` 也给出实际目标步。上例有 1 个标签、1 个跳转、3 条转移和 1 个终步。

### 改步名和标签

打开副本并查询原生图元编号后，调用 `inspect_pro7_sfc`。在本例新建的 `ReturnCycle` 中，步 7 的标签为 6，跳转为 11。以下操作先改步名，再把标签和关联跳转的名称一同改为 `TryAgain`。

```json
{
  "chart": "ReturnCycle",
  "changes": [
    {"op": "rename_step", "id": 7, "name": "RepeatWork"},
    {"op": "rename_label", "id": 6, "name": "TryAgain"}
  ]
}
```

步名与标签名独立。`rename_step` 保留原标签。`rename_label` 的预检结果会列出受影响的 `jump_ids`。要把一个跳转改到另一已标注的普通步，使用 `redirect_jump`，把 `id` 设为跳转编号，把 `target` 设为目标步编号。修改后每个标签仍需有跳转引用。核对后用 `save_pro7_sfc` 另存。普通对象重构接口不处理含 SFC 的工程。

## 验证范围

创建时复核图元、双向连线、每条转移的前后步、条件、动作、子正文、工程目录、任务和配置。生成副本后仍应在目标版本的 Pro7 执行全编译。导出 ASC 时，Pro7 会重新编号并合并分支图元，核对依据包括逻辑转移、选择顺序和正文。

上面的 `NestedCycle` 已由 Pro7 7.7.5.0 离线全编译，388 步，0 错误、0 警告。保存副本和独立导出的完整 ASC 都通过回读。此结果只覆盖示例使用的 ST 子正文，不代表实机运行验证。

回跳样例的图形记录通过 Pro7 7.7.5.0 全编译，74 步，0 错误、0 警告。独立导出的 ASC 使用 `CONNECT … TO` 表示标签，以 `CONNECT … FROM` 引用跳转的转移。读回时同时校验名称、编号、目标步和条件。旧版仅用步名充当跳转目标的合成样例不能作为 IDE 编译依据。

五图综合样例另覆盖三层嵌套、选择支路直接进入并行组、并行内再并行、多处回跳共用标签。Pro7 7.7.5.0 离线全编译 1286 步，0 错误、0 警告。生成文件、编译保存副本和降为 7.7.4 格式的副本均核对了全部 57 条转移、3 个标签、4 个跳转和 4 段 ST 子正文。本次使用原版 7.7.4.0 重新全编译该兼容副本，仍为 1286 步、0 错误、0 警告，回读程序和配置一致。
