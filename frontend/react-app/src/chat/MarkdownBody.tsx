import { memo } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { safeLink } from "./chatBehavior";

export const MarkdownBody = memo(function MarkdownBody({ text }: { text: string }) {
  return <div className="react-chat__markdown">
    <Markdown
      skipHtml
      disallowedElements={["img"]}
      remarkPlugins={[remarkGfm]}
      urlTransform={(url, key) => key === "href" ? safeLink(url) ?? "" : ""}
      components={{
        a: ({ children, href }) => href
          ? <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>
          : <span>{children}</span>,
        table: ({ children }) => <div className="react-chat__table-wrap" role="region"
          aria-label="横向滚动表格" tabIndex={0}><table>{children}</table></div>,
      }}
    >{text}</Markdown>
  </div>;
});
