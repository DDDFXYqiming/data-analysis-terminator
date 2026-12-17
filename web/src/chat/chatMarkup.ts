import { defaultSchema } from "rehype-sanitize";

export const schema = {
  ...defaultSchema,
  tagNames: [...(defaultSchema.tagNames ?? []).filter(tag=>tag!=="source" && tag!=="picture"), "mark","kbd","details","summary","sub","sup","div","span"],
  attributes: {
    ...defaultSchema.attributes,
    "*": [...(defaultSchema.attributes?.["*"] ?? []), "style"],
    code: [["className", /^language-[\w+-]+$/, "math-inline", "math-display"]],
    details: ["open"],
  },
};

type Node = {
  tagName?: string;
  value?: string;
  properties?: Record<string, unknown>;
  children?: Node[];
};

function declarations(input:string) {
  const result:string[]=[];
  for (const decl of input.split(";")) {
    const [key,value]=decl.toLowerCase().split(":").map(s=>s.trim());
    if (!value) continue;
    if (/^(color|background-color)$/.test(key) && /^(#[a-f\d]{3,8}|[a-z]{3,18}|rgba?\([\d., %]+\))$/.test(value)
      || key==="font-weight" && /^(bold|normal|[1-9]00)$/.test(value)
      || key==="font-style" && value==="italic"
      || key==="text-align" && /^(center|left|right)$/.test(value)
      || key==="text-decoration" && /^(underline|line-through)$/.test(value)
      || key==="display" && /^(flex|inline-block)$/.test(value)
      || key==="gap" && /^\d{1,2}px$/.test(value)) result.push(key+":"+value);
  }
  return result.join(";");
}

export function localStyles() {
  return (root:Node)=>{
    const rules = new Map<string,string>();
    const elements:Node[]=[];
    function visit(node:Node) {
      if (node.tagName==="style") {
        const css=node.children?.[0]?.value?.slice(0,4096) ?? "";
        for (const match of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
          const key=match[1].trim();
          if (/^\.?[\w-]+$/.test(key)) rules.set(key,declarations(match[2]));
        }
        node.children=[];
      } else if(node.tagName) elements.push(node);
      node.children?.forEach(visit);
    }
    visit(root);
    for (const element of elements) {
      const props=element.properties ??= {};
      const classes=Array.isArray(props.className)?props.className:[];
      const style=[rules.get(element.tagName!), ...classes.map(c=>rules.get("."+c)),declarations(String(props.style??""))].filter(Boolean).join(";");
      if(style) props.style=style;
      else delete props.style;
    }
  };
}
