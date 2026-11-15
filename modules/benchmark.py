#!/usr/bin/env python3
# -*- coding: utf_8 -*-

import os
import time
import json
import filelock
import subprocess
from mypylib import (
	MyPyClass,
	Dict,
	bcolors,
	run_as_root,
	color_print,
	get_timestamp,
	timestamp2datetime,
	timeago
)
from speedkit import Speedkit
from decorators import publick
from utils import (
	run_subprocess,
	format_number,
	print_table,
)


class Module():
	def __init__(self, local):
		self.name = "benchmark"
		self.local = local
		self.mandatory = True
		self.daemon_interval = 60
		self.lock_path = f"{self.local.buffer.my_work_dir}benchmark.lock"
		self.local.add_log(f"{self.name} module init done", "debug")
	#end define

	@publick
	def get_console_commands(self):
		commands = list()

		benchmark = Dict()
		benchmark.cmd = "benchmark"
		benchmark.func = self.run_benchmark
		benchmark.desc = self.local.translate("benchmark_cmd")
		commands.append(benchmark)

		return commands
	#end define

	@publick
	def run_benchmark(self, args):
		names = [name for name in ["disk", "network"] if name in args]
		if len(names) == 0:
			names = ["disk", "network"]
		for name in names:
			if not self.is_benchmark_done(name) or "--force" in args:
				try:
					self.do_benchmark(name)
				except filelock.Timeout:
					color_print("{red}Benchmark is already running, try again later{endc}")
					return
				except Exception as ex:
					color_print(f"{{red}}Benchmark {name} error: {ex}{{endc}}")
					print()
					continue
			self.print_benchmark(name)
	#end define

	def print_benchmark(self, name):
		benchmark = self.local.db.benchmark
		print(f"last {name} benchmark time:", timeago(self.get_benchmark_timestamp(name)))
		table = list()
		if name == "disk":
			disk = benchmark.disk
			table += [["Test type", "Read speed", "Write speed", "Read iops", "Write iops"]]
			table += [["RND-4K-QD64", disk.qd64.read, disk.qd64.write, disk.qd64.read_iops, disk.qd64.write_iops]]
			table += [["RND-4K-QD1", disk.qd1.read, disk.qd1.write, disk.qd1.read_iops, disk.qd1.write_iops]]
		else:
			network = benchmark.network
			table += [["Test type", "Download (Mbit/s)", "Upload (Mbit/s)"]]
			table += [["Speedtest", format_number(network.download /10**6), format_number(network.upload /10**6)]]
		print_table(table)
		print()
	#end define

	def do_benchmark(self, name):
		with filelock.FileLock(self.lock_path, timeout=0):
			self.local.add_log(f"Benchmark {name} is running")
			if name == "disk":
				result = self.disk_benchmark()
			else:
				result = self.network_benchmark()
			self.save_benchmark(name, result)
	#end define

	def get_benchmark_timestamp(self, name):
		benchmark = self.local.db.benchmark
		if benchmark == None or benchmark.get(name) == None:
			return None
		return benchmark.get(f"{name}_timestamp", benchmark.timestamp)
	#end define

	def is_benchmark_done(self, name):
		life_time = 3600 *24 *7
		timestamp = self.get_benchmark_timestamp(name)
		if timestamp == None:
			return False
		if timestamp + life_time < get_timestamp():
			return False
		return True
	#end define

	@publick
	def daemon(self):
		if self.is_benchmark_done("disk") and self.is_benchmark_done("network"):
			return
		if self.local.db.ton_storage == None:
			return
		retry_time = 3600 *24
		start_time = self.local.db.get("benchmark_start_time", 0)
		if start_time + retry_time > get_timestamp():
			return
		time.sleep(60)
		self.local.db.benchmark_start_time = get_timestamp()
		for name in ["disk", "network"]:
			if self.is_benchmark_done(name):
				continue
			try:
				self.do_benchmark(name)
			except filelock.Timeout:
				self.local.db.benchmark_start_time = 0
				self.local.add_log("Benchmark is already running", "info")
				return
			except Exception as ex:
				self.local.add_log(f"Benchmark {name} error: {ex}", "error")
	#end define

	def save_benchmark(self, name, result):
		self.local.add_log("start save_benchmark function", "debug")
		if self.local.db.benchmark == None:
			self.local.db.benchmark = Dict()
		benchmark = self.local.db.benchmark
		benchmark[name] = result
		benchmark[f"{name}_timestamp"] = get_timestamp()
		if benchmark.disk_timestamp != None and benchmark.network_timestamp != None:
			benchmark.timestamp = min(benchmark.disk_timestamp, benchmark.network_timestamp)
	#end define

	def network_benchmark(self):
		self.local.add_log("start Speedkit network test", "debug")
		result = Speedkit().run()
		return Dict(result.to_dict())
	#end define

	def disk_benchmark(self):
		self.local.add_log("start disk_benchmark function", "debug")
		if self.local.db.ton_storage == None:
			raise Exception("ton-storage is not installed")
		test_path = self.local.db.ton_storage.storage_path
		test_file = f"{test_path}/test.img"

		fio_args = ["fio", "--name=test", f"--filename={test_file}", "--runtime=15", "--blocksize=4k",
			"--ioengine=libaio", "--direct=1", "--size=4G", "--randrepeat=1", "--gtod_reduce=1"]
		read_args = fio_args + ["--readwrite=randread"]
		write_args = fio_args + ["--readwrite=randwrite"]
		qd64_read_args = read_args + ["--iodepth=64"]
		qd64_write_args = write_args + ["--iodepth=64"]
		qd1_read_args = read_args + ["--iodepth=1"]
		qd1_write_args = write_args + ["--iodepth=1"]
		
		result = Dict()
		result.qd64 = Dict()
		result.qd1 = Dict()
		result.qd64.name = "RND-4K-QD64"
		result.qd1.name = "RND-4K-QD1"

		try:
			if os.path.exists(test_file):
				os.remove(test_file)
			self.local.add_log("start fio test file layout", "debug")
			run_subprocess(fio_args + ["--create_only=1"], timeout=300)

			self.local.add_log("start RND-4K-QD64 read test", "debug")
			qd64_read_result = run_subprocess(qd64_read_args, timeout=30)

			self.local.add_log("start RND-4K-QD64 write test", "debug")
			qd64_write_result = run_subprocess(qd64_write_args, timeout=30)

			self.local.add_log("start RND-4K-QD1 read test", "debug")
			qd1_read_result = run_subprocess(qd1_read_args, timeout=30)

			self.local.add_log("start RND-4K-QD1 write test", "debug")
			qd1_write_result = run_subprocess(qd1_write_args, timeout=30)
		finally:
			if os.path.exists(test_file):
				os.remove(test_file)
		#end try

		result.qd64.read, result.qd64.read_iops = self.parse_fio_result(qd64_read_result, mode="read")
		result.qd64.write, result.qd64.write_iops = self.parse_fio_result(qd64_write_result, mode="write")
		result.qd1.read, result.qd1.read_iops = self.parse_fio_result(qd1_read_result, mode="read")
		result.qd1.write, result.qd1.write_iops = self.parse_fio_result(qd1_write_result, mode="write")

		return result
	#end define

	def parse_fio_result(self, fio_result, mode):
		if mode not in ["read", "write"]:
			raise Exception(f"parse_fio_result error: unknown mode {mode}")
		#end if

		find_result = fio_result.find(f"{mode}:")
		if find_result < 0:
			raise Exception(f"parse_fio_result error: {mode} not found")
		#end if

		need_line = fio_result[find_result:]
		null, iops_buff, bw_buff, *null = need_line.split(' ')
		null, iops_text = iops_buff.split('=')
		null, bw = bw_buff.split('=')
		iops = iops_text.replace(',', '')
		return bw, iops
	#end define
#end class
