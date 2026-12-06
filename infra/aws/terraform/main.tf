# Testbed B (revision 2): a dedicated Kubernetes cluster in AWS.
#
#   cp        control plane (kubeadm), also runs Metrics Server
#   worker-1..3  run the web pods
#   load      load generator and experiment runner, outside the cluster
#
# All five machines are c7i-flex.large (2 vCPU, 4 GiB; Free-plan eligible) in
# one public subnet of Mumbai (ap-south-1a), with fixed private IPs so that
# experiment/plan_aws.json can name the worker nodes. SSH is open only to
# the operator's address; everything else stays inside the security group.
# Every resource carries the tag Project=hpa-eval, which the IAM policy in
# infra/aws/iam/ requires.

terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

provider "aws" {
  region  = "ap-south-1"
  profile = var.aws_profile
  default_tags {
    tags = {
      Project = "hpa-eval"
    }
  }
}

variable "aws_profile" {
  type    = string
  default = "cloudscale-tf"
}

variable "admin_cidr" {
  description = "Operator's public IPv4 address in CIDR form (x.x.x.x/32), the only source allowed to SSH"
  type        = string
}

variable "public_key_path" {
  type    = string
  default = "~/.ssh/hpa_eval_ed25519.pub"
}

variable "instance_type" {
  type    = string
  default = "c7i-flex.large"
}

locals {
  nodes = {
    cp       = "10.42.1.10"
    worker-1 = "10.42.1.11"
    worker-2 = "10.42.1.12"
    worker-3 = "10.42.1.13"
    load     = "10.42.1.20"
  }
}

data "aws_ami" "ubuntu" {
  most_recent = true
  owners      = ["099720109477"] # Canonical
  filter {
    name   = "name"
    values = ["ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*"]
  }
  filter {
    name   = "architecture"
    values = ["x86_64"]
  }
}

resource "aws_vpc" "main" {
  cidr_block           = "10.42.0.0/16"
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = { Name = "hpa-eval" }
}

resource "aws_internet_gateway" "main" {
  vpc_id = aws_vpc.main.id
  tags   = { Name = "hpa-eval" }
}

resource "aws_subnet" "main" {
  vpc_id                  = aws_vpc.main.id
  cidr_block              = "10.42.1.0/24"
  availability_zone       = "ap-south-1a"
  map_public_ip_on_launch = true
  tags                    = { Name = "hpa-eval" }
}

resource "aws_route_table" "main" {
  vpc_id = aws_vpc.main.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.main.id
  }
  tags = { Name = "hpa-eval" }
}

resource "aws_route_table_association" "main" {
  subnet_id      = aws_subnet.main.id
  route_table_id = aws_route_table.main.id
}

resource "aws_security_group" "nodes" {
  name        = "hpa-eval-nodes"
  description = "Testbed B: all traffic between the machines, SSH from the operator only"
  vpc_id      = aws_vpc.main.id
  tags        = { Name = "hpa-eval-nodes" }
}

resource "aws_vpc_security_group_ingress_rule" "self" {
  security_group_id            = aws_security_group.nodes.id
  referenced_security_group_id = aws_security_group.nodes.id
  ip_protocol                  = "-1"
  description                  = "cluster and load traffic between the testbed machines"
}

resource "aws_vpc_security_group_ingress_rule" "ssh" {
  security_group_id = aws_security_group.nodes.id
  cidr_ipv4         = var.admin_cidr
  ip_protocol       = "tcp"
  from_port         = 22
  to_port           = 22
  description       = "SSH from the operator"
}

resource "aws_vpc_security_group_egress_rule" "all" {
  security_group_id = aws_security_group.nodes.id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "-1"
  description       = "package and image downloads"
}

locals {
  # Revision 4: further clusters run in their own Terraform workspace.
  suffix = terraform.workspace == "default" ? "" : "-${terraform.workspace}"
}

resource "aws_key_pair" "operator" {
  key_name   = "hpa-eval${local.suffix}"
  public_key = file(pathexpand(var.public_key_path))
}

resource "aws_instance" "node" {
  for_each               = local.nodes
  ami                    = data.aws_ami.ubuntu.id
  instance_type          = var.instance_type
  subnet_id              = aws_subnet.main.id
  private_ip             = each.value
  vpc_security_group_ids = [aws_security_group.nodes.id]
  key_name               = aws_key_pair.operator.key_name
  # Kubernetes routes pod traffic through the nodes.
  source_dest_check = false

  metadata_options {
    http_tokens   = "required"
    http_endpoint = "enabled"
  }

  root_block_device {
    volume_type = "gp3"
    volume_size = 30
    encrypted   = true
    # Only tags set at launch: the IAM policy allows tagging only while creating.
    tags        = { Project = "hpa-eval" }
  }

  tags = { Name = "hpa-eval${local.suffix}-${each.key}", Role = each.key }
}

output "public_ips" {
  value = { for k, v in aws_instance.node : k => v.public_ip }
}

output "private_ips" {
  value = local.nodes
}

output "ami" {
  value = data.aws_ami.ubuntu.name
}
