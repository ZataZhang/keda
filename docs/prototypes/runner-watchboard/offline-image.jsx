import React from "react";
/** 直接使用随包图标。 */
export default function OfflineImage({ src, className, alt }) {
  return <img src={src} className={className} alt={alt} />;
}
