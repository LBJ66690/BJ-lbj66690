import type { Conditions } from "../api/types";

const fields = [
  { name: "destination", title: "目的地" },
  { name: "start_date", title: "开始日期", type: "date" },
  { name: "days", title: "天数", type: "number", min: 1, max: 7 },
  { name: "adults", title: "成人", type: "number", min: 1, max: 6 },
  { name: "children", title: "儿童", type: "number", min: 0, max: 5 },
  { name: "child_ages", title: "儿童年龄" },
  { name: "budget_yuan", title: "预算（元）", type: "number", min: 1, max: 10000000 },
  { name: "budget_scope", title: "预算口径", choices: [["group", "全团"], ["person", "人均"]] },
  { name: "must_visit", title: "必去点" },
  { name: "pace", title: "节奏", choices: [["慢节奏", "慢节奏"], ["常规节奏", "常规节奏"]] },
  { name: "return_constraint", title: "返程约束" },
] as const;
type Field = typeof fields[number];
export type ConditionDraft = { version?: number; values: Record<string, string> };
export const emptyConditions: ConditionDraft = { values: {} };

export function readConditionPatch(draft: ConditionDraft) {
  const changes: Record<string, string | number | number[]> = {};
  for (const field of fields) {
    const raw = draft.values[field.name]?.trim();
    if (!raw) continue;
    if (field.name === "child_ages") {
      const ages = raw.split(/[、，, ]+/).map(Number);
      if (!/^\d{1,2}(?:[、，, ]+\d{1,2})*$/.test(raw) || ages.some(age => age > 17)) {
        return { issue: "儿童年龄请填写 0 到 17 周岁的整数。" } as const;
      }
      changes[field.name] = ages;
    } else if ("min" in field) {
      const number = Number(raw);
      if (!Number.isInteger(number) || number < field.min || number > field.max) {
        return { issue: field.title + "请填写 " + field.min + " 到 " + field.max + " 的整数。" } as const;
      }
      changes[field.name] = number;
    } else changes[field.name] = raw;
  }
  return { patch: draft.version !== undefined && Object.keys(changes).length
    ? { form_version: draft.version, changes } : undefined };
}

export function TravelConditions({ state, draft, onChange, disabled }: {
  state: Conditions; draft: ConditionDraft; onChange: (value: ConditionDraft) => void; disabled: boolean;
}) {
  const fieldValue = (field: Field) => {
    const value = state.slots[field.name]?.value;
    return Array.isArray(value) ? value.join("、") : value == null ? "" : String(value);
  };
  const stale = draft.version !== undefined && state.version !== draft.version;
  return <>
    <p>修改的条件随下一条普通消息提交。</p>
    {stale && <p role="alert">会话条件版本已变化。核对当前条件后，再确认使用新的版本。</p>}
    <fieldset className="react-chat__travel-fields" disabled={disabled}>
      <legend className="react-chat__sr-only">随下一条消息提交行程条件</legend>
      {fields.map(field => {
        const current = state.slots[field.name];
        const known = fieldValue(field);
        const value = draft.values[field.name] ?? known;
        const update = (input: string) => {
          const values = { ...draft.values };
          if (input === known) delete values[field.name];
          else values[field.name] = input;
          onChange({ values, version: Object.keys(values).length ? draft.version ?? state.version : undefined });
        };
        return <label key={field.name}>{field.title}
          {"choices" in field
            ? <select value={value} onChange={event => update(event.target.value)}>
              <option value="">请选择</option>
              {value && !field.choices.some(([id]) => id === value) && <option value={value}>{value}</option>}
              {field.choices.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
            </select>
            : <input type={"type" in field ? field.type : "text"} value={value}
              min={"min" in field ? field.min : undefined} max={"max" in field ? field.max : undefined}
              maxLength={"type" in field ? undefined : 120} onChange={event => update(event.target.value)} />}
          <small>{Object.hasOwn(draft.values, field.name) ? "已编辑 · 待提交"
            : !known ? "待填写" : current?.confirmed_input ? "用户已确认" : "对话带入 · 待核对"}</small>
        </label>;
      })}
    </fieldset>
    {stale && <button type="button" disabled={disabled} onClick={() => onChange({ ...draft, version: state.version })}>
      核对完毕，按当前版本提交
    </button>}
  </>;
}
