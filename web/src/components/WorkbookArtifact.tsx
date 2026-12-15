import { useEffect, useState } from "react";
import { Alert, Empty, Select, Spin } from "antd";
import { fetchSheet, humanError, type WorkbookFile, type WorkbookPreview } from "../api";

export default function WorkbookArtifact({ file }: { file: WorkbookFile }) {
  const [sheet, setSheet] = useState(0);
  const [names, setNames] = useState<string[]>([]);
  const [data, setData] = useState<WorkbookPreview | null>(null);
  const [error, setError] = useState("");
  const fileKey = JSON.stringify(file);
  useEffect(() => {
    const controller = new AbortController();
    setData(null);
    setError("");
    fetchSheet(JSON.parse(fileKey), sheet, controller.signal).then(result => {
      if (controller.signal.aborted) return;
      setNames(result.sheets);
      setData(result);
    }).catch(e => {
      if (!controller.signal.aborted) setError(humanError(e));
    });
    return () => controller.abort();
  }, [fileKey, sheet]);

  const width = Math.max(0, ...(data?.rows.map(row => row.length) ?? []));
  return (
    <section className="workbook-preview" aria-label="Excel 台账预览">
      <div className="workbook-tools">
        {names.length > 0 && <Select aria-label="选择工作表" value={sheet} showSearch optionFilterProp="label"
          options={names.map((label, value) => ({ label, value }))} onChange={setSheet} />}
        <span>只读预览 · 最多 20 行、40 列{data && (data.moreRows || data.moreColumns) ? " · 完整内容请下载" : ""}</span>
      </div>
      {error ? <Alert type="warning" title={error} /> : !data ? <Spin /> : !width
        ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="此工作表没有可显示的数据" />
        : <div className="workbook-scroll" tabIndex={0}>
            <table aria-label={names[sheet]}>
              <tbody>{data.rows.map((row, i) => (
                <tr key={i}>
                  <th scope="row">{i + 1}</th>
                  {Array.from({ length: width }, (_, j) =>
                    <td key={j}>{row[j] ?? ""}</td>)}
                </tr>
              ))}</tbody>
            </table>
          </div>}
    </section>
  );
}
