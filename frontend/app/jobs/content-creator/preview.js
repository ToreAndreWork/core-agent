import { useState } from "react";

function webUrl(value) {
  try {
    const url = new URL(value);
    if (["https:", "http:"].includes(url.protocol) && !url.username && !url.password) return url;
  } catch { /* Local catalog references aren't links. */ }
}

function Source({ label, value }) {
  if (!value) return null;
  const url = webUrl(value);
  return <div><dt>{label}</dt><dd>{url
    ? <a href={url.href} target="_blank" rel="noopener noreferrer">{url.hostname} <span aria-label="opens in new tab">↗</span></a>
    : value}</dd></div>;
}

function Media({ image }) {
  const [failed, setFailed] = useState(false);
  const url = webUrl(image.url);
  // Keep catalog SVGs in an image context, never a link or inline document.
  const src = typeof image.url === "string" && image.url.startsWith("data:image/svg+xml,")
    ? image.url : url?.protocol === "https:" ? url.href : null;
  return <figure>{src && !failed
    ? <img src={src} alt={image.description || "Draft image"} loading="lazy" referrerPolicy="no-referrer" onError={() => setFailed(true)} />
    : <figcaption>Image unavailable{image.description && ` · ${image.description}`}</figcaption>}</figure>;
}

export default function Preview({ post }) {
  const instagram = post.platform === "instagram";
  return <article className={`post ${instagram ? "instagram" : "facebook"}`}>
    <div className="post-head"><div className="line"><span aria-hidden="true" className="platform-icon">{instagram ? "◎" : "f"}</span>
      <h3>{post.platform}</h3></div><span className="badge">Draft</span></div>
    {instagram && post.image && <Media image={post.image} />}
    <p className="caption">{post.caption}</p>
    {!instagram && post.image && <Media image={post.image} />}
    <dl className="sources"><Source label="Location" value={post.location_id} />
      <Source label="Location source" value={post.source} /><Source label="Image source" value={post.image?.source} /></dl>
  </article>;
}
