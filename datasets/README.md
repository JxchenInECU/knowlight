# datasets/ — 领域资料总目录

各知识库的**原始资料**（PDF / Word / HTML 等任意格式）放这里，按知识库名分子目录。

```
datasets/
├── autosar_r25_11/     ← AUTOSAR 规范 PDF
├── iso26262/           ← ISO 26262 标准 PDF
└── <kb_name>/          ← 新领域的资料
```

## 约定

- **子目录名 = 知识库名**（`knowledge_bases/<kb_name>/config.json` 的 kb_name）
- 不限于 PDF——未来支持 Markdown/HTML 等格式时，同目录放对应文件
- 此目录**不进 git**（资料通常有版权/体积大），见 `.gitignore`

## 各部署方式怎么用这个目录

### Docker 部署

`.env` 里设 `DATA_DIR`（或留空用默认 `../../datasets`，相对 `` 即工程根 datasets/），
compose 自动挂载到容器 `/data`。

### 本地部署（Win/Linux）

每知识库的 ENV 直接指向子目录：
```cmd
set AUTOSAR_DOC_DIR=Z:\knowlight\datasets\autosar_r25_11
```

> doc_dir_env 机制详见 `docs/NEW-DOMAIN-GUIDE.md` §7.4。

## 添加新领域资料

```bash
# 1. 建子目录（名字和知识库名一致）
mkdir datasets/mydomain

# 2. 放资料进去
cp /path/to/your/docs/*.pdf datasets/mydomain/

# 3. Docker：volume 已挂整个 datasets/，自动可见，无需改 compose
#    本地：set MYDOMAIN_DOC_DIR=datasets/mydomain
```
