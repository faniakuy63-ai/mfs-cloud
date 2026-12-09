# Mexico Faith Studio · 云端站（Streamlit Community Cloud）

数据不在仓库里：数据库整库存在 Cloudflare KV，经 Worker 代理读写；
图片/成片/字幕也在 KV，通过 Worker 的 /asset/ 端点访问。

## 部署步骤
1. GitHub 建一个**私有**仓库（名字随意，例如 mfs-cloud）。
2. 把这个目录推上去（不含任何密钥）。
3. Streamlit Community Cloud → New app → 选这个仓库 → main file 填 `app/main.py`。
4. App → Settings → Secrets，粘贴 `.streamlit/secrets.toml.example` 里的内容并填真实密钥。
5. 部署完成后拿到固定网址 `https://<名字>.streamlit.app`。

## 注意
- Streamlit Cloud 只有约 1GB 内存、没有持久磁盘，**不适合批量渲染 30 条视频**；
  生产仍在本地电脑跑，云站负责看数据、审核文案、查发布状态。
- 免费档长时间没人访问会休眠，第一次打开需要几十秒唤醒。
