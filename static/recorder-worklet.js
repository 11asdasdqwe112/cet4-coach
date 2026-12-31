/**
 * 采集麦克风 PCM 的 AudioWorklet 处理器。
 * 每 128 帧回调一次，把当前输入的单声道 Float32 数据发给主线程。
 */
class PcmRecorder extends AudioWorkletProcessor {
  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (channel && channel.length) {
      this.port.postMessage(channel.slice(0));
    }
    return true;
  }
}

registerProcessor("pcm-recorder", PcmRecorder);
