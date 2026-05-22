# AWS EC2 Deployment Guide

This guide deploys both parts of the project on one EC2 instance:

- Streamlit UI at `http://YOUR_EC2_PUBLIC_IP/`
- FastAPI API at `http://YOUR_EC2_PUBLIC_IP/api/`

The API and Streamlit processes stay private on localhost. Only Nginx is public.

## 1. Prepare AWS

1. Sign in to AWS.
2. Open EC2.
3. Choose a region close to you, for example `us-east-1`.
4. Click `Launch instance`.
5. Name it `portfolio-agent`.
6. Choose `Ubuntu Server 22.04 LTS` or `Ubuntu Server 24.04 LTS`.
7. Choose instance type `t3.micro` or `t2.micro`.
8. Create or select a key pair, for example `portfolio-agent-key.pem`.
9. In security group settings, allow:
   - SSH, port `22`, from `My IP` only.
   - HTTP, port `80`, from `0.0.0.0/0`.
   - HTTPS, port `443`, from `0.0.0.0/0` if you will add a domain and SSL.
10. Do not open ports `8000` or `8501`.
11. Use at least `12 GB` storage.
12. Launch the instance.
13. Copy the instance public IPv4 address.

## 2. Connect From Windows PowerShell

Go to the folder containing your `.pem` file:

```powershell
cd C:\Users\farhaan\Downloads
```

Lock down the key permissions:

```powershell
icacls .\portfolio-agent-key.pem /inheritance:r
icacls .\portfolio-agent-key.pem /grant:r "$env:USERNAME:R"
```

Connect:

```powershell
ssh -i .\portfolio-agent-key.pem ubuntu@YOUR_EC2_PUBLIC_IP
```

## 3. Install Server Packages

Run these commands on the EC2 instance:

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip nginx git unzip
```

## 4. Put The Project On EC2

Recommended: push this project to a private GitHub repository, then clone it:

```bash
sudo mkdir -p /opt/portfolio-agent
sudo chown ubuntu:ubuntu /opt/portfolio-agent
git clone YOUR_PRIVATE_REPO_URL /opt/portfolio-agent
cd /opt/portfolio-agent
```

If you upload a zip instead, do not include `.env`, `portfolio_database.db`, `.pytest_cache`, `__pycache__`, logs, or reports.

## 5. Create Python Environment

Run on EC2:

```bash
cd /opt/portfolio-agent
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

## 6. Create The Database

Run:

```bash
python db_setup.py
python evaluate_agent.py --include-hybrid
python api_smoke_test.py
deactivate
```

Expected result:

```text
Combined Accuracy: 12/12 (100.0%)
```

## 7. Add Gemini Environment Variables

Do not put secrets in Git. Store them in a server-only environment file:

```bash
sudo nano /etc/portfolio-agent.env
```

Paste:

```text
GEMINI_API_KEY=your_real_key_here
GEMINI_MODEL=gemini-2.5-flash
```

Save, then secure it:

```bash
sudo chown root:root /etc/portfolio-agent.env
sudo chmod 600 /etc/portfolio-agent.env
```

If your API key was ever shared publicly, regenerate it before deploying.

## 8. Install Systemd Services

Copy the service templates:

```bash
sudo cp /opt/portfolio-agent/deployment/ec2/portfolio-api.service /etc/systemd/system/portfolio-api.service
sudo cp /opt/portfolio-agent/deployment/ec2/portfolio-streamlit.service /etc/systemd/system/portfolio-streamlit.service
```

If your app path or Linux username is different from `/opt/portfolio-agent` and `ubuntu`, edit both files:

```bash
sudo nano /etc/systemd/system/portfolio-api.service
sudo nano /etc/systemd/system/portfolio-streamlit.service
```

Start the services:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now portfolio-api
sudo systemctl enable --now portfolio-streamlit
```

Check status:

```bash
sudo systemctl status portfolio-api --no-pager
sudo systemctl status portfolio-streamlit --no-pager
```

## 9. Configure Nginx

Copy the Nginx config:

```bash
sudo cp /opt/portfolio-agent/deployment/ec2/nginx-portfolio-agent.conf /etc/nginx/sites-available/portfolio-agent
sudo ln -sf /etc/nginx/sites-available/portfolio-agent /etc/nginx/sites-enabled/portfolio-agent
sudo rm -f /etc/nginx/sites-enabled/default
```

Validate and reload:

```bash
sudo nginx -t
sudo systemctl reload nginx
```

## 10. Test On EC2

Run on the EC2 instance:

```bash
curl http://127.0.0.1:8000/health
curl -I http://127.0.0.1:8501
curl -I http://localhost
curl http://localhost/api/health
```

## 11. Test From Your Browser

Open:

```text
http://YOUR_EC2_PUBLIC_IP/
```

FastAPI docs:

```text
http://YOUR_EC2_PUBLIC_IP/api/docs
```

Health check:

```text
http://YOUR_EC2_PUBLIC_IP/api/health
```

## 12. View Logs

Streamlit logs:

```bash
sudo journalctl -u portfolio-streamlit -f
```

API logs:

```bash
sudo journalctl -u portfolio-api -f
```

Nginx logs:

```bash
sudo tail -f /var/log/nginx/error.log
```

## 13. Add HTTPS With A Domain

Skip this if you only have the public IP. If you have a domain:

1. Create an `A` record pointing the domain to the EC2 public IP.
2. Edit Nginx config:

```bash
sudo nano /etc/nginx/sites-available/portfolio-agent
```

Change:

```text
server_name _;
```

to:

```text
server_name yourdomain.com;
```

Reload Nginx:

```bash
sudo nginx -t
sudo systemctl reload nginx
```

Install Certbot:

```bash
sudo apt install -y certbot python3-certbot-nginx
sudo certbot --nginx -d yourdomain.com
```

Test:

```text
https://yourdomain.com/
https://yourdomain.com/api/docs
```

## 14. Deploy Updates Later

When you change code:

```bash
cd /opt/portfolio-agent
git pull
source .venv/bin/activate
pip install -r requirements.txt
python db_setup.py
python evaluate_agent.py --include-hybrid
python api_smoke_test.py
deactivate
sudo systemctl restart portfolio-api portfolio-streamlit
sudo systemctl reload nginx
```

## 15. Troubleshooting

If the UI does not load:

```bash
sudo systemctl status portfolio-streamlit --no-pager
sudo journalctl -u portfolio-streamlit -n 80 --no-pager
```

If the API does not load:

```bash
sudo systemctl status portfolio-api --no-pager
sudo journalctl -u portfolio-api -n 80 --no-pager
```

If Nginx fails:

```bash
sudo nginx -t
sudo journalctl -u nginx -n 80 --no-pager
```

If the database is missing:

```bash
cd /opt/portfolio-agent
source .venv/bin/activate
python db_setup.py
deactivate
sudo systemctl restart portfolio-api portfolio-streamlit
```

## 16. Cleanup To Avoid Charges

When you are done with the assessment demo:

1. Stop or terminate the EC2 instance.
2. Release any Elastic IP you created.
3. Delete old EBS volumes and snapshots if you no longer need them.
