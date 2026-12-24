# 手机端本地向量模型

`model_int8.onnx` 和 `vocab.txt` 用于 Android 端的本地语义回忆。

- 模型：BAAI/bge-small-zh-v1.5 的 int8 量化 ONNX 版本；
- 上游项目：<https://huggingface.co/BAAI/bge-small-zh-v1.5>
- 用途：把文本编码为本地向量，供记忆检索使用；
- 许可证：MIT；
- 数据位置：模型随 APK 打包，向量结果保存在各设备本地，不参与设备同步。

模型是派生资源，不改变项目代码的 Apache-2.0 许可证。若替换模型，请同时更新
本文件、第三方声明和 APK 的模型加载路径。
