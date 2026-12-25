// Local, silent animatic. Render with the reviewed PNG directory as --public-dir.
import React from 'react';
import {Composition, Img, Sequence, registerRoot, staticFile, useCurrentFrame} from 'remotion';

const track = __YAP_TRACK__;

const Panel = ({asset, frames}) => {
  const t = useCurrentFrame() / Math.max(1, frames - 1);
  const image = {width: '100%', height: '100%', objectFit: 'contain'};
  const src = staticFile(asset);
  if (track.effect === 'vfx') {
    const shift = 2 * Math.sin(t * Math.PI);
    return <>
      <Img src={src} style={{...image, filter: 'grayscale(100%) contrast(120%)'}} />
      <Img src={src} style={{...image, position: 'absolute', mixBlendMode: 'screen',
        filter: 'hue-rotate(160deg)', opacity: 0.4, transform: 'translateX(' + shift + '%)'}} />
    </>;
  }
  const scale = track.effect === 'motion' ? 1 + 0.1 * t : 1 + 0.05 * (1 - t)**3;
  return <Img src={src} style={{...image, transform: 'scale(' + scale + ')'}} />;
};

const Animatic = () => (
  <>
    {track.panels.map(({asset, start, frames}) => (
      <Sequence key={asset} from={start} durationInFrames={frames}>
        <Panel asset={asset} frames={frames} />
      </Sequence>
    ))}
  </>
);

const Root = () => (
  <Composition
    id="YapAnimatic"
    component={Animatic}
    width={track.width}
    height={track.height}
    fps={track.fps}
    durationInFrames={track.total_frames}
  />
);

registerRoot(Root);
