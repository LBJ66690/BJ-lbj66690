import { useState } from 'react';
import { MapPin } from 'lucide-react';

interface ArtworkCropPreviewProps {
  imageUrl: string;
  alt: string;
  x: number;
  y: number;
  scale?: number;
  className?: string;
}

export function ArtworkCropPreview({
  imageUrl,
  alt,
  x,
  y,
  scale = 3.4,
  className = '',
}: ArtworkCropPreviewProps) {
  const [failed, setFailed] = useState(false);

  const minShift = 100 - 100 * scale;
  const tx = Math.max(minShift, Math.min(0, 50 - x * scale));
  const ty = Math.max(minShift, Math.min(0, 50 - y * scale));

  if (failed) {
    return (
      <div
        className={`relative flex flex-col items-center justify-center bg-[#EBE5D9] text-[#57534E] ${className}`}
      >
        <MapPin className="w-6 h-6 mb-1.5 text-[#193B2D]/60" aria-hidden="true" />
        <span className="text-xs font-medium px-3 text-center">{alt}</span>
      </div>
    );
  }

  return (
    <div className={`relative overflow-hidden bg-[#EBE5D9] ${className}`}>
      <img
        src={imageUrl}
        alt={alt}
        referrerPolicy="no-referrer"
        onError={() => setFailed(true)}
        className="w-full h-full object-cover select-none pointer-events-none"
        style={{
          transformOrigin: '0 0',
          transform: `translate(${tx}%, ${ty}%) scale(${scale})`,
        }}
      />
      <div
        className="pointer-events-none absolute inset-0 ring-1 ring-inset ring-black/10"
        aria-hidden="true"
      />
    </div>
  );
}
