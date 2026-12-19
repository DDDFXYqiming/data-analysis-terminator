import { Select } from "antd";
import type { LedgerSheet } from "../api";
import { groupKey, groupingOptions } from "../ledgerGrouping";

export default function LedgerGroupField({ sheet, label, disabled, onChange }: {
  sheet: LedgerSheet;
  label: string;
  disabled: boolean;
  onChange: (key: string | undefined) => void;
}) {
  const unsupported = Boolean(sheet.options.nested) || sheet.options.table_display === true;
  if (unsupported && !("group_by" in sheet.options)) return null;
  return (
    <div className="ledger-cols-head">
      <label>
        按列拆工作表{" "}
        <Select size="small" style={{ minWidth: 160 }} aria-label={label}
          disabled={disabled} allowClear showSearch optionFilterProp="label"
          placeholder="不拆分" value={groupKey(sheet)} options={unsupported ? [] : groupingOptions(sheet)}
          onChange={onChange} />
      </label>
      <span className="ledger-cols-hint">
        先应用筛选和导出行数，再按实际值拆表；分组名称会显示在工作表名。空值和缺字段分开，不会把拆表当作一个固定表自动核对。
      </span>
    </div>
  );
}
