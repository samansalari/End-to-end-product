// Local, silent animatic. Render with the reviewed PNG directory as --public-dir.
import React from 'react';
import {Composition, Img, Sequence, registerRoot, staticFile} from 'remotion';

const track = __YAP_TRACK__;

const Animatic = () => (
  <>
    {track.panels.map(({asset, start, frames}) => (
      <Sequence key={asset} from={start} durationInFrames={frames}>
        <Img
          src={staticFile(asset)}
          style={{width: '100%', height: '100%', objectFit: 'contain'}}
        />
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
